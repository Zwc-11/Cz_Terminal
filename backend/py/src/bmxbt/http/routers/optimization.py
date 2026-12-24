from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import load_settings
from bmxbt.engine.optimization import (
    METRIC_DIRECTIONS,
    build_surface,
    cast_param_value,
    collect_ma_periods,
    iter_grid_batches,
    iter_grid_rows,
    normalize_engine_mode,
    prepare_ma_cache,
)
from bmxbt.optimize import annotate_neighbor_robustness

from ..contracts import (
    ApiResponse,
    OptimizationRequest,
    OptimizationResponse,
    OptimizationRunData,
    OptimizationRunRequest,
    OptimizationSurface,
    StrategyRunRequest,
    SweepRequest,
    SweepResponse,
)
from ..runtime import API_VERSION, json_default
from ..strategy_service import execute_strategy_run


router = APIRouter()


@router.post("/api/optimize/grid", response_model=ApiResponse[OptimizationResponse])
def optimize_grid(request: OptimizationRequest) -> ApiResponse[OptimizationResponse]:
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for optimization")

    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    settings = load_settings()
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.dataset.symbol,
        request.dataset.timeframe,
        request.dataset.start,
        request.dataset.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found for optimization range")

    timestamps = bars_df.get_column("ts").to_list() if "ts" in bars_df.columns else []
    opens = bars_df.get_column("open").to_list() if "open" in bars_df.columns else []
    closes = bars_df.get_column("close").to_list() if "close" in bars_df.columns else []
    if not timestamps or not opens or not closes:
        raise HTTPException(status_code=400, detail="Bars missing required columns")

    engine_mode = normalize_engine_mode(request.engine_mode)
    ma_cache = None
    if engine_mode == "fast":
        periods = collect_ma_periods(param_names, param_values)
        ma_cache = prepare_ma_cache(closes, periods)

    max_workers = max(1, (os.cpu_count() or 2) - 1)
    runs = []
    metric_key = request.metric
    direction = METRIC_DIRECTIONS.get(metric_key, "max")
    best_row: Optional[Dict[str, Any]] = None

    for row in iter_grid_rows(
        param_names,
        param_values,
        timestamps,
        opens,
        closes,
        ma_cache,
        engine_mode,
        request.fees_bps,
        max_workers,
    ):
        runs.append(row)
        metric_value = row.get(metric_key)
        if metric_value is None:
            continue
        if best_row is None:
            best_row = row
            continue
        best_value = best_row.get(metric_key)
        if best_value is None:
            best_row = row
            continue
        if direction == "min" and metric_value < best_value:
            best_row = row
        if direction != "min" and metric_value > best_value:
            best_row = row

    surface = None
    axis_x = request.axis.x if request.axis else None
    axis_y = request.axis.y if request.axis else None
    if request.include_surface and axis_x and axis_y and axis_x != axis_y:
        x_values = next((param.values for param in request.params if param.name == axis_x), None)
        y_values = next((param.values for param in request.params if param.name == axis_y), None)
        if x_values and y_values:
            surface_data = build_surface(runs, axis_x, axis_y, metric_key, x_values, y_values)
            surface = OptimizationSurface(**surface_data)

    return ApiResponse(data=OptimizationResponse(runs=runs, best=best_row, surface=surface))


def optimize_grid_stream_impl(request: OptimizationRequest) -> StreamingResponse:
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for optimization")

    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    total = 1
    for values in param_values:
        total *= len(values)

    settings = load_settings()
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.dataset.symbol,
        request.dataset.timeframe,
        request.dataset.start,
        request.dataset.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found for optimization range")

    timestamps = bars_df.get_column("ts").to_list() if "ts" in bars_df.columns else []
    opens = bars_df.get_column("open").to_list() if "open" in bars_df.columns else []
    closes = bars_df.get_column("close").to_list() if "close" in bars_df.columns else []
    if not timestamps or not opens or not closes:
        raise HTTPException(status_code=400, detail="Bars missing required columns")

    engine_mode = normalize_engine_mode(request.engine_mode)
    ma_cache = None
    if engine_mode == "fast":
        periods = collect_ma_periods(param_names, param_values)
        ma_cache = prepare_ma_cache(closes, periods)

    max_workers = max(1, (os.cpu_count() or 2) - 1)
    metric_key = request.metric
    chunk_size = 25

    def event_stream() -> Any:
        completed = 0
        best_row: Optional[Dict[str, Any]] = None
        yield json.dumps({"version": API_VERSION, "type": "meta", "total": total}, default=json_default) + "\n"
        try:
            for batch in iter_grid_batches(
                param_names,
                param_values,
                timestamps,
                opens,
                closes,
                ma_cache,
                engine_mode,
                request.fees_bps,
                metric_key,
                chunk_size,
                max_workers,
            ):
                completed = batch.completed
                best_row = batch.best
                payload = {
                    "version": API_VERSION,
                    "type": "batch",
                    "runs": batch.runs,
                    "completed": batch.completed,
                    "total": batch.total,
                    "progress": batch.progress,
                    "best": batch.best,
                }
                yield json.dumps(payload, default=json_default) + "\n"

            yield json.dumps(
                {
                    "version": API_VERSION,
                    "type": "complete",
                    "best": best_row,
                    "completed": completed,
                    "total": total,
                },
                default=json_default,
            ) + "\n"
        except Exception as exc:
            yield json.dumps(
                {"version": API_VERSION, "type": "error", "message": str(exc)},
                default=json_default,
            ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@router.api_route("/api/optimize/grid/stream", methods=["POST", "GET"])
async def optimize_grid_stream(request: Request) -> StreamingResponse:
    data: Optional[Dict[str, Any]] = None
    if request.method == "POST":
        try:
            data = await request.json()
        except Exception:
            data = None
    if data is None:
        raw = request.query_params.get("request")
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="Invalid optimization request payload")
    if data is None:
        raise HTTPException(status_code=400, detail="Optimization request missing")
    try:
        parsed = OptimizationRequest.model_validate(data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return optimize_grid_stream_impl(parsed)


@router.post("/api/optimize/run", response_model=ApiResponse[OptimizationRunData])
def optimize_run(request: OptimizationRunRequest) -> ApiResponse[OptimizationRunData]:
    allowed_fields = set(StrategyRunRequest.model_fields.keys())
    payload = {
        "symbol": request.dataset.symbol,
        "start": request.dataset.start,
        "end": request.dataset.end,
        "tf": request.dataset.timeframe,
        "fees_bps": request.fees_bps,
        "slippage_bps": request.slippage_bps,
        "engine_mode": request.engine_mode,
        "strategy_name": "ma_crossover",
        "allow_short": request.position_mode == "net",
    }
    for name, value in request.params.items():
        if name in allowed_fields:
            payload[name] = cast_param_value(name, value)
    run_data = execute_strategy_run(StrategyRunRequest(**payload))
    return ApiResponse(data=OptimizationRunData(run_id=run_data.run_id, metrics=run_data.metrics))


@router.post("/runs/sweep", response_model=ApiResponse[SweepResponse])
def run_sweep(request: SweepRequest) -> ApiResponse[SweepResponse]:
    params = list(request.param_grid.items())
    if len(params) < 2:
        raise HTTPException(status_code=400, detail="Provide at least 2 parameters for sweep")
    (name_a, vals_a), (name_b, vals_b) = params[:2]
    runs = []
    best_sharpe = None
    best_pnl = None
    best_sharpe_val = -1e9
    best_pnl_val = -1e9
    best_summary: Optional[Dict[str, object]] = None

    for a in vals_a:
        for b in vals_b:
            payload = {
                "symbol": request.symbol,
                "start": request.start,
                "end": request.end,
                "tf": request.tf,
                "fees_bps": request.fees_bps,
                "slippage_bps": request.slippage_bps,
                "strategy_name": request.strategy_name,
                "fast_period": 20,
                "slow_period": 50,
                "use_ema": False,
                "allow_short": request.position_mode == "net",
            }
            for name, value in {name_a: a, name_b: b}.items():
                if name in payload:
                    payload[name] = cast_param_value(name, value)
            run_data = execute_strategy_run(StrategyRunRequest(**payload))
            run_id = run_data.run_id
            metrics = run_data.metrics
            sharpe = float(metrics.get("sharpe", 0.0))
            pnl = float(metrics.get("total_return", 0.0))
            run_row: Dict[str, object] = {
                "run_id": run_id,
                name_a: a,
                name_b: b,
                "sharpe": sharpe,
                "total_return": pnl,
                "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
                "profit_factor": float(metrics.get("profit_factor", 0.0)),
                "win_rate": float(metrics.get("win_rate", 0.0)),
            }
            if request.fee_stress:
                # Re-run at 2x fees to expose fee-fragile edges (AUDIT Phase 10).
                stress_payload = {**payload, "fees_bps": request.fees_bps * 2.0}
                stress = execute_strategy_run(StrategyRunRequest(**stress_payload))
                stress_return = float(stress.metrics.get("total_return", 0.0))
                run_row["total_return_2x_fees"] = stress_return
                run_row["fee_stress_delta"] = round(pnl - stress_return, 4)
            runs.append(run_row)
            if sharpe > best_sharpe_val:
                best_sharpe_val = sharpe
                best_sharpe = run_id
            if pnl > best_pnl_val:
                best_pnl_val = pnl
                best_pnl = run_id
            if sharpe >= best_sharpe_val:
                best_summary = {
                    "run_id": run_id,
                    "params": {name_a: a, name_b: b},
                    "metrics": metrics,
                }

    # Rank by parameter-space robustness (neighbour-median sharpe), not the raw
    # in-sample spike, per AUDIT Phase 10.
    annotate_neighbor_robustness(runs, [name_a, name_b], ["sharpe"])
    most_robust: Optional[str] = None
    best_robust_val: Optional[float] = None
    for row in runs:
        value = row.get("robust_sharpe")
        if isinstance(value, (int, float)) and value == value:  # exclude NaN
            if best_robust_val is None or value > best_robust_val:
                best_robust_val = float(value)
                most_robust = str(row["run_id"])

    payload = SweepResponse(
        runs=runs,
        best_by_sharpe=best_sharpe,
        best_by_pnl=best_pnl,
        best=best_summary,
        most_robust=most_robust,
    )
    return ApiResponse(data=payload)
