from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, WebSocket

from bmxbt.api_helpers import load_market_bars
from bmxbt.artifacts import compute_run_id, data_manifest_from_bars, diff_runs
from bmxbt.backtest.engine import TradeFill, execute_orders
from bmxbt.config import load_settings
from bmxbt.engine.metrics import compute_metrics
from bmxbt.io.scan import scan_lake_ts
from bmxbt.utils import parse_tf_to_ms

from ..backtest_utils import (
    build_blotter_from_fills,
    build_blotter_from_trades,
    build_orders,
    equity_and_positions,
    fills_from_price,
    rows_from_data,
    trades_from_fills,
)
from ..contracts import (
    ApiResponse,
    BlotterData,
    BlotterRow,
    EquityData,
    EquityPoint,
    PositionRow,
    PositionsData,
    RunListData,
    RunDetailData,
    RunDiffData,
    RunRequest,
    RunResponse,
    RunStatusData,
    RunSummary,
    TradeRow,
    TradesData,
)
from ..runtime import API_VERSION, RUNS, get_registry, get_run, list_persisted_runs, logger


router = APIRouter()


@router.post("/runs", response_model=ApiResponse[RunResponse])
def create_run(request: RunRequest) -> ApiResponse[RunResponse]:
    settings = load_settings()
    if not request.start or not request.end:
        raise HTTPException(status_code=400, detail="start/end are required")
    if request.slippage_model not in {"depth", "none", "bps"}:
        raise HTTPException(status_code=400, detail="Invalid slippage_model")
    if request.execution_timing not in {"next_open", "same_close"}:
        raise HTTPException(status_code=400, detail="Invalid execution_timing")

    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.symbol,
        request.tf,
        request.start,
        request.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found. Build bars cache or ingest indexPriceKlines.")
    bars_df = bars_df.rename({"ts": "bar_ts"})
    tf_ms = parse_tf_to_ms(request.tf)
    orders = build_orders(bars_df, qty=1.0, tf_ms=tf_ms, timing=request.execution_timing)

    fills: List[TradeFill]
    if request.slippage_model == "depth":
        book_lf = scan_lake_ts(
            settings.lake_root,
            "bookDepth",
            request.symbol,
            request.start,
            request.end,
            columns=None,
        )
        if book_lf is not None:
            book_df = book_lf.collect()
            if not book_df.is_empty():
                fills = execute_orders(
                    orders,
                    book_df,
                    settings.depth_levels,
                    request.fees_bps,
                    use_rust=True,
                )
            else:
                logger.warning("bookDepth data empty for range, falling back to price-based slippage")
                fills = fills_from_price(
                    orders, bars_df, request.fees_bps, "bps", request.slippage_bps, tf_ms
                )
        else:
            logger.warning("bookDepth data not found for range, falling back to price-based slippage")
            fills = fills_from_price(
                    orders, bars_df, request.fees_bps, "bps", request.slippage_bps, tf_ms
                )
    else:
        fills = fills_from_price(
            orders,
            bars_df,
            request.fees_bps,
            request.slippage_model,
            request.slippage_bps,
            tf_ms,
        )

    equity_df, positions_df = equity_and_positions(bars_df, fills)
    trades = trades_from_fills(fills)
    metrics = compute_metrics(equity_df, trades, positions_df, tf_ms)

    params = {
        "fees_bps": request.fees_bps,
        "slippage_model": request.slippage_model,
        "slippage_bps": request.slippage_bps,
        "execution_timing": request.execution_timing,
        "max_leverage": request.max_leverage,
        "position_mode": request.position_mode,
        "qty": 1.0,
    }
    manifest = data_manifest_from_bars(
        bars_df, symbol=request.symbol, tf=request.tf, start=request.start, end=request.end
    )
    run_id = compute_run_id("backtest", params, manifest)
    blotter = build_blotter_from_fills(fills, trades)
    created_at = datetime.now(tz=timezone.utc).isoformat()
    RUNS[run_id] = {
        "equity": equity_df,
        "positions": positions_df,
        "trades": trades,
        "metrics": metrics,
        "blotter": blotter,
        "created_at": created_at,
    }
    get_registry().save(
        run_id,
        kind="backtest",
        params=params,
        data_manifest=manifest,
        metrics=metrics,
        equity=equity_df,
        trades=trades,
        positions=positions_df,
        blotter=blotter,
        created_at=created_at,
    )
    return ApiResponse(data=RunResponse(run_id=run_id))


@router.get("/runs", response_model=ApiResponse[RunListData])
def list_runs() -> ApiResponse[RunListData]:
    summaries = list_persisted_runs()
    return ApiResponse(data=RunListData(runs=[RunSummary(**row) for row in summaries]))


@router.get("/runs/diff", response_model=ApiResponse[RunDiffData])
def run_diff(base: str, other: str) -> ApiResponse[RunDiffData]:
    # Declared before /runs/{run_id} so "diff" is not treated as a run id.
    registry = get_registry()
    base_record = registry.load(base)
    other_record = registry.load(other)
    if base_record is None or other_record is None:
        raise HTTPException(status_code=404, detail="Run not found")
    result = diff_runs(base_record, other_record)
    return ApiResponse(
        data=RunDiffData(
            base=base,
            other=other,
            config_diff=result["config_diff"],
            metric_diff=result["metric_diff"],
        )
    )


@router.get("/runs/{run_id}/metrics", response_model=ApiResponse[Dict[str, Any]])
def run_metrics(run_id: str) -> ApiResponse[Dict[str, Any]]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return ApiResponse(data=run["metrics"])


@router.get("/runs/{run_id}/equity", response_model=ApiResponse[EquityData])
def run_equity(run_id: str) -> ApiResponse[EquityData]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    rows = rows_from_data(run.get("equity"))
    return ApiResponse(data=EquityData(rows=[EquityPoint(**row) for row in rows]))


@router.get("/runs/{run_id}/blotter", response_model=ApiResponse[BlotterData])
def run_blotter(run_id: str) -> ApiResponse[BlotterData]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    blotter = run.get("blotter") or build_blotter_from_trades(run.get("trades", []))
    return ApiResponse(data=BlotterData(rows=[BlotterRow(**row) for row in blotter]))


@router.get("/runs/{run_id}/trades", response_model=ApiResponse[TradesData])
def run_trades(run_id: str) -> ApiResponse[TradesData]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return ApiResponse(data=TradesData(rows=[TradeRow(**row) for row in run["trades"]]))


@router.get("/runs/{run_id}/positions", response_model=ApiResponse[PositionsData])
def run_positions(run_id: str) -> ApiResponse[PositionsData]:
    run = get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    rows = rows_from_data(run.get("positions"))
    return ApiResponse(data=PositionsData(rows=[PositionRow(**row) for row in rows]))


@router.get("/runs/status", response_model=ApiResponse[RunStatusData])
def run_status() -> ApiResponse[RunStatusData]:
    last_id = next(reversed(RUNS), None) if RUNS else None
    payload = RunStatusData(active=False, id=last_id, progress=0, events_per_sec=0)
    return ApiResponse(data=payload)


@router.get("/runs/{run_id}", response_model=ApiResponse[RunDetailData])
def run_detail(run_id: str) -> ApiResponse[RunDetailData]:
    # Provenance comes from the persisted artifact (config.yaml); every run is
    # written to the registry, so this is the authoritative source.
    record = get_registry().load(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return ApiResponse(
        data=RunDetailData(
            run_id=run_id,
            config=record.get("config", {}),
            metrics=record.get("metrics", {}),
        )
    )


@router.websocket("/ws/runs/{run_id}")
async def run_ws(ws: WebSocket, run_id: str) -> None:
    await ws.accept()
    if get_run(run_id) is None:
        await ws.send_json({"version": API_VERSION, "status": "error", "message": "Run not found"})
        await ws.close()
        return
    await ws.send_json(
        {
            "version": API_VERSION,
            "status": "completed",
            "progress": 100,
            "eventsPerSec": 0,
        }
    )
    await ws.close()
