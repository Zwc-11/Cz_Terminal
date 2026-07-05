from __future__ import annotations

import concurrent.futures
import itertools
import json
import os
import time
from typing import Any, Dict, Iterable, List, Optional

import polars as pl
from fastapi import HTTPException
from fastapi.responses import StreamingResponse

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import load_settings
from bmxbt.engine.optimization import METRIC_DIRECTIONS
from bmxbt.optimize import annotate_neighbor_robustness
from bmxbt.engine.replay import (
    MarketReplayEngine,
    ReplayConfig,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    load_python_strategy,
)
from bmxbt.engine.replay.engine import build_trades_from_fills
from bmxbt.engine.replay.metrics import compute_replay_metrics
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms

from .contracts import ReplaySweepRequest
from .replay_bar import run_bar_strategy
from .replay_workers import parse_fill_model, parse_market_fill
from .runtime import API_VERSION, compute_drawdowns, json_default, logger, strategy_needs_event_callbacks


def replay_sweep_impl(request: ReplaySweepRequest) -> StreamingResponse:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay sweep only supports python strategies")
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for sweep")

    sweep_id = f"SWEEP-{os.urandom(4).hex().upper()}"
    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    total = 1
    for values in param_values:
        total *= len(values)

    settings = load_settings()
    max_combos = int(os.getenv("BMXBT_SWEEP_MAX_COMBOS", "20000"))
    if total > max_combos:
        raise HTTPException(
            status_code=400,
            detail=f"Sweep too large ({total} combos). Max allowed is {max_combos}.",
        )
    start_dt, end_dt = parse_datetime_range(request.dataset.start, request.dataset.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    stats = estimate_event_counts(settings, request.dataset.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else None
    metric_key = request.metric
    direction = METRIC_DIRECTIONS.get(metric_key, "max")
    max_workers = max(1, (os.cpu_count() or 2) - 1)
    top_k = int(os.getenv("BMXBT_SWEEP_TOPK", "10"))
    run_dir = settings.data_root / "runs" / sweep_id
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "sweep_results.parquet"
    topk_path = run_dir / "topK" / "topk.json"
    uses_events = strategy_needs_event_callbacks(request.strategy_source)
    sweep_mode = (request.mode or "auto").lower()
    use_bar_sweep = sweep_mode in {"auto", "bars", "bar", "fast"} and not uses_events

    bars_rows: Optional[List[Dict[str, Any]]] = None
    if use_bar_sweep:
        bars_df, _ = load_market_bars(
            settings.cache_root,
            settings.lake_root,
            request.dataset.symbol,
            request.dataset.timeframe,
            request.dataset.start,
            request.dataset.end,
        )
        if bars_df.is_empty():
            logger.info("replay_sweep_bar_fallback symbol=%s tf=%s", request.dataset.symbol, request.dataset.timeframe)
            use_bar_sweep = False
        else:
            bars_rows = bars_df.sort("ts").to_dicts()

    def run_combo_bar(idx: int, values: List[Any]) -> Dict[str, Any]:
        if bars_rows is None:
            return {"combo_id": idx, "error": "Bars not loaded"}
        params = dict(zip(param_names, values))
        strategy = load_python_strategy(request.strategy_source, params)
        _, recorder = run_bar_strategy(
            strategy=strategy,
            bars_rows=bars_rows,
            start_ms=start_ms,
            fees_bps=request.fees_bps,
            max_leverage=request.max_leverage,
            max_equity_points=2000,
        )
        equity_rows = recorder.equity_points
        compute_drawdowns(equity_rows)
        trades = build_trades_from_fills(recorder.fills)
        tf_ms = parse_tf_to_ms(request.dataset.timeframe)
        metrics = compute_replay_metrics(equity_rows, trades, recorder.positions, tf_ms)
        row = {"combo_id": idx, "params": params}
        row.update(params)
        row.update(metrics)
        return row

    def run_combo(idx: int, values: List[Any]) -> Dict[str, Any]:
        if use_bar_sweep:
            return run_combo_bar(idx, values)
        params = dict(zip(param_names, values))
        config = ReplayConfig(
            symbol=request.dataset.symbol,
            start_ts=start_ms,
            end_ts=end_ms,
            depth_levels=settings.depth_levels,
            fees_bps=request.fees_bps,
            maker_fee_bps=request.maker_fee_bps,
            taker_fee_bps=request.taker_fee_bps,
            fill_model=parse_fill_model(request.fill_model),
            market_fill=parse_market_fill(request.market_fill),
            slippage_bps=request.slippage_bps,
            queue_alpha=request.queue_alpha,
            latency_ms=request.latency_ms,
            seed=request.seed,
            deterministic=request.deterministic,
            bar_interval_ms=bar_interval_ms,
            max_equity_points=2000,
            max_leverage=request.max_leverage,
            position_mode=request.position_mode,
            risk_enabled=request.risk_enabled,
            risk_limits=request.risk_limits,
        )
        strategy = load_python_strategy(request.strategy_source, params)
        trades_iter = iter_trade_events(settings, request.dataset.symbol, start_ms, end_ms)
        snapshots_iter = iter_snapshot_events(settings, request.dataset.symbol, start_ms, end_ms)
        engine = MarketReplayEngine(config, trades_iter, snapshots_iter, stats=stats, strategy=strategy)
        result = engine.run()
        row = {"combo_id": idx, "params": params}
        row.update(params)
        row.update(result.metrics)
        return row

    def event_stream() -> Iterable[str]:
        completed = 0
        best_row: Optional[Dict[str, Any]] = None
        all_rows: List[Dict[str, Any]] = []
        top_rows: List[Dict[str, Any]] = []
        start_wall = time.time()
        last_heartbeat = start_wall
        combo_timeout_s = float(os.getenv("BMXBT_SWEEP_COMBO_TIMEOUT_S", "600"))
        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "meta",
                "run_id": sweep_id,
                "total": total,
                "events_total": stats.trades + stats.snapshots,
            },
            default=json_default,
        ) + "\n"

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
        futures: Dict[concurrent.futures.Future, tuple[int, float]] = {}
        combo_iter = iter(enumerate(itertools.product(*param_values)))
        exhausted = False
        try:
            while not exhausted or futures:
                while not exhausted and len(futures) < max_workers:
                    try:
                        combo_idx, values = next(combo_iter)
                    except StopIteration:
                        exhausted = True
                        break
                    futures[executor.submit(run_combo, combo_idx, list(values))] = (combo_idx, time.time())

                done, _ = concurrent.futures.wait(
                    futures.keys(), timeout=1.0, return_when=concurrent.futures.FIRST_COMPLETED
                )
                now = time.time()
                batch: List[Dict[str, Any]] = []

                if done:
                    for fut in done:
                        futures.pop(fut, None)
                        try:
                            row = fut.result()
                            all_rows.append(row)
                            top_rows.append(row)
                            if len(top_rows) > max(top_k * 2, top_k):
                                missing = float("inf") if direction == "min" else float("-inf")
                                top_rows = sorted(
                                    top_rows,
                                    key=lambda item: item.get(metric_key, missing),
                                    reverse=(direction != "min"),
                                )[:top_k]
                            batch.append(row)
                            completed += 1
                            metric_value = row.get(metric_key)
                            if metric_value is not None:
                                if best_row is None:
                                    best_row = row
                                else:
                                    best_value = best_row.get(metric_key)
                                    if best_value is None:
                                        best_row = row
                                    elif direction == "min" and metric_value < best_value:
                                        best_row = row
                                    elif direction != "min" and metric_value > best_value:
                                        best_row = row
                        except Exception as exc:
                            batch.append({"combo_id": -1, "error": str(exc)})
                            completed += 1

                if combo_timeout_s > 0 and futures:
                    timed_out = [
                        (fut, meta)
                        for fut, meta in futures.items()
                        if now - meta[1] > combo_timeout_s
                    ]
                    for fut, (combo_idx, _) in timed_out:
                        fut.cancel()
                        futures.pop(fut, None)
                        batch.append({"combo_id": combo_idx, "error": f"timeout>{int(combo_timeout_s)}s"})
                        completed += 1

                if batch:
                    yield json.dumps(
                        {
                            "version": API_VERSION,
                            "type": "batch",
                            "run_id": sweep_id,
                            "runs": batch,
                            "completed": completed,
                            "total": total,
                            "progress": round((completed / total) * 100, 2) if total else 0.0,
                            "best": best_row,
                        },
                        default=json_default,
                    ) + "\n"

                if now - last_heartbeat >= 1.0:
                    yield json.dumps(
                        {
                            "version": API_VERSION,
                            "type": "heartbeat",
                            "run_id": sweep_id,
                            "completed": completed,
                            "total": total,
                            "progress": round((completed / total) * 100, 2) if total else 0.0,
                            "active": len(futures),
                            "elapsed_s": round(now - start_wall, 2),
                        },
                        default=json_default,
                    ) + "\n"
                    last_heartbeat = now
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        try:
            if all_rows:
                pl.DataFrame(all_rows).write_parquet(results_path)
            if top_rows:
                topk_path.parent.mkdir(parents=True, exist_ok=True)
                topk_path.write_text(json.dumps(top_rows, indent=2), encoding="utf-8")
        except Exception:
            pass

        # Rank by parameter-space robustness (neighbour-median), not the in-sample
        # spike (AUDIT Phase 10). Error rows lack param columns, so exclude them.
        valid_rows = [row for row in all_rows if "error" not in row]
        annotate_neighbor_robustness(valid_rows, param_names, [metric_key])
        robust_key = f"robust_{metric_key}"
        most_robust: Optional[Dict[str, Any]] = None
        best_robust: Optional[float] = None
        for row in valid_rows:
            value = row.get(robust_key)
            if isinstance(value, (int, float)) and value == value:  # exclude NaN
                if best_robust is None:
                    best_robust = float(value)
                    most_robust = row
                    continue
                better = (value > best_robust) if direction != "min" else (value < best_robust)
                if better:
                    best_robust = float(value)
                    most_robust = row

        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "complete",
                "run_id": sweep_id,
                "best": best_row,
                "most_robust": most_robust,
                "completed": completed,
                "total": total,
            },
            default=json_default,
        ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")
