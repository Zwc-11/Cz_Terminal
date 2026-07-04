from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Iterator

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import load_settings
from bmxbt.engine.replay import (
    FillModel,
    MarketFillModel,
    MarketReplayEngine,
    ReplayConfig,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    iter_funding_events,
    load_python_strategy,
)
from bmxbt.engine.replay.bin_writer import build_event_bin_ms
from bmxbt.engine.replay.engine import build_trades_from_fills
from bmxbt.engine.replay.metrics import compute_replay_metrics
from bmxbt.engine.replay.models import Fill
from bmxbt.engine.replay.perf import PerfTracker
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms

from .replay_bar import run_bar_strategy
from .runtime import (
    REPLAY_RUNS,
    atomic_write_json,
    compute_drawdowns,
    event_bin_complete,
    find_cpp_engine,
    logger,
    read_jsonl,
)


def parse_fill_model(value: str) -> FillModel:
    try:
        return FillModel(value)
    except Exception:
        return FillModel.CONSERVATIVE


def parse_market_fill(value: str) -> MarketFillModel:
    try:
        return MarketFillModel(value)
    except Exception:
        return MarketFillModel.DEPTH


def bar_replay_worker(run_id: str, request: Any) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    run_dir = run_state.get("run_dir") or (settings.data_root / "runs" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    progress_path = run_state.get("progress_path") or (run_dir / "progress.json")
    run_state["progress_path"] = progress_path

    start_dt, _ = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    bar_interval = request.bar_interval or "1m"

    def write_progress(stage: str, processed: int, total: int, ts: int) -> None:
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": processed,
            "total_events_est": total,
            "pct": round((processed / total) * 100, 2) if total else 0.0,
            "ev_per_s": 0.0,
            "ts": ts,
        }
        atomic_write_json(Path(progress_path), payload)
        run_state["events_processed"] = processed

    write_progress("bar_init", 0, 0, int(time.time() * 1000))
    try:
        bars_df, _ = load_market_bars(
            settings.cache_root,
            settings.lake_root,
            request.symbol,
            bar_interval,
            request.start,
            request.end,
        )
    except Exception as exc:
        run_state["status"] = "error"
        run_state["error"] = f"Failed to load bars: {exc}"
        write_progress("error", 0, 0, int(time.time() * 1000))
        return

    if bars_df.is_empty():
        run_state["status"] = "error"
        run_state["error"] = "No bars found for requested range"
        write_progress("error", 0, 0, int(time.time() * 1000))
        return

    bars_rows = bars_df.to_dicts()
    total = len(bars_rows)
    run_state["total_events_est"] = total
    write_progress("bar", 0, total, int(time.time() * 1000))

    try:
        strategy = load_python_strategy(request.strategy_source, request.params)
    except Exception as exc:
        run_state["status"] = "error"
        run_state["error"] = f"Strategy load failed: {exc}"
        write_progress("error", 0, total, int(time.time() * 1000))
        return

    try:
        _, recorder = run_bar_strategy(
            strategy=strategy,
            bars_rows=bars_rows,
            start_ms=start_ms,
            fees_bps=request.fees_bps,
            max_leverage=request.max_leverage,
            max_equity_points=request.max_equity_points,
            progress_cb=lambda idx, current_total: write_progress("bar", idx, current_total, int(time.time() * 1000)),
        )
    except Exception as exc:
        run_state["status"] = "error"
        run_state["error"] = f"Bar replay failed: {exc}"
        write_progress("error", run_state.get("events_processed", 0), total, int(time.time() * 1000))
        return

    equity_rows = recorder.equity_points
    compute_drawdowns(equity_rows)
    trades = build_trades_from_fills(recorder.fills)
    tf_ms = parse_tf_to_ms(bar_interval)
    metrics = compute_replay_metrics(equity_rows, trades, recorder.positions, tf_ms)
    result_payload = {
        "run_id": run_id,
        "metrics": metrics,
        "equity": equity_rows,
        "blotter": recorder.fills,
        "trades": trades,
        "positions": recorder.positions,
        "risk_events": [],
    }
    atomic_write_json(run_dir / "result.json", result_payload)
    run_state["result"] = result_payload
    run_state["status"] = "completed"
    write_progress("complete", total, total, int(time.time() * 1000))


def replay_worker(run_id: str, request: Any) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    run_dir = settings.data_root / "runs" / run_id
    progress_path = run_dir / "progress.json"
    result_path = run_dir / "result.json"
    perf_path = run_dir / "perf.json"
    run_state["run_dir"] = run_dir
    run_state["progress_path"] = progress_path
    start_dt, end_dt = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)

    stats = estimate_event_counts(settings, request.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else None
    config = ReplayConfig(
        symbol=request.symbol,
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
        max_equity_points=request.max_equity_points,
        progress_interval_ms=request.progress_interval_ms,
        max_leverage=request.max_leverage,
        position_mode=request.position_mode,
        risk_enabled=request.risk_enabled,
        risk_limits=request.risk_limits,
    )

    strategy = load_python_strategy(request.strategy_source, request.params) if request.strategy_source else None
    perf = PerfTracker()

    def timed_iter(iterator: Iterator[object]) -> Iterator[object]:
        while True:
            t0 = time.perf_counter()
            try:
                item = next(iterator)
            except StopIteration:
                return
            perf.mark_decode(time.perf_counter() - t0)
            yield item

    trades_iter = timed_iter(iter_trade_events(settings, request.symbol, start_ms, end_ms))
    snapshots_iter = timed_iter(iter_snapshot_events(settings, request.symbol, start_ms, end_ms))
    # Funding accrues only if fundingRate data has been ingested for this range;
    # otherwise the iterator is empty and the run is unchanged.
    funding_iter = iter_funding_events(settings, request.symbol, start_ms, end_ms)
    engine = MarketReplayEngine(
        config, trades_iter, snapshots_iter, stats=stats, strategy=strategy, perf=perf, funding=funding_iter
    )
    run_state["engine"] = engine

    total_events = stats.trades + stats.snapshots
    run_state["total_events_est"] = total_events
    last_progress_ts = time.perf_counter()
    last_progress_events = 0
    progress_interval_s = max(request.progress_interval_ms / 1000.0, 0.05)

    def write_progress(events: int, ts: int, stage: str = "replay") -> None:
        nonlocal last_progress_ts, last_progress_events
        now = time.perf_counter()
        if now - last_progress_ts < progress_interval_s and events != 0:
            return
        delta_events = events - last_progress_events
        delta_time = max(now - last_progress_ts, 1e-6)
        ev_per_s = round(delta_events / delta_time, 2)
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": events,
            "total_events_est": total_events,
            "pct": round((events / total_events) * 100, 2) if total_events else 0.0,
            "ev_per_s": ev_per_s,
            "ts": ts,
        }
        t0 = time.perf_counter()
        atomic_write_json(progress_path, payload)
        perf.mark_sink(time.perf_counter() - t0)
        perf.mark_progress_write()
        last_progress_ts = now
        last_progress_events = events
        run_state["events_processed"] = events

    def emit(payload: Dict[str, Any]) -> None:
        if payload.get("type") == "progress":
            write_progress(int(payload.get("events", 0)), int(payload.get("ts", 0)), stage="replay")

    write_progress(0, start_ms, stage="init")

    try:
        result = engine.run(emit=emit)
    except Exception as exc:
        run_state["error"] = str(exc)
        write_progress(perf.events_processed, int(time.time() * 1000), stage="error")
        run_state["status"] = "error"
        perf.finish()
        t0 = time.perf_counter()
        atomic_write_json(perf_path, perf.to_dict())
        perf.mark_sink(time.perf_counter() - t0)
        return

    run_state["result"] = result
    write_progress(result.events_processed, int(time.time() * 1000), stage="complete")
    run_state["status"] = "completed"
    perf.finish()
    t0 = time.perf_counter()
    atomic_write_json(perf_path, perf.to_dict())
    perf.mark_sink(time.perf_counter() - t0)

    result_payload = {
        "run_id": run_id,
        "metrics": result.metrics,
        "equity": result.equity,
        "blotter": result.blotter,
        "trades": result.trades,
        "positions": result.positions,
        "risk_events": result.risk_events,
    }
    t0 = time.perf_counter()
    atomic_write_json(result_path, result_payload)
    perf.mark_sink(time.perf_counter() - t0)
    logger.info("replay_perf run_id=%s %s", run_id, perf.to_dict())


def cpp_worker(run_id: str, request: Any) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    repo_root = Path(__file__).resolve().parents[4]
    cpp_engine = find_cpp_engine(repo_root)
    if not cpp_engine:
        run_state["status"] = "error"
        run_state["error"] = "C++ engine binary not found"
        return

    run_dir = run_state.get("run_dir") or (settings.data_root / "runs" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    progress_path = run_state.get("progress_path") or (run_dir / "progress.json")
    run_state["progress_path"] = progress_path

    start_dt, end_dt = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else 60_000
    stats = estimate_event_counts(settings, request.symbol, start_ms, end_ms)
    total_events = stats.trades + stats.snapshots
    run_state["total_events_est"] = total_events

    last_progress_ts = time.perf_counter()
    last_progress_events = 0

    def write_progress(stage: str, processed: int, ts: int) -> None:
        nonlocal last_progress_ts, last_progress_events
        now = time.perf_counter()
        delta_events = processed - last_progress_events
        delta_time = max(now - last_progress_ts, 1e-6)
        ev_per_s = round(delta_events / delta_time, 2) if processed else 0.0
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": processed,
            "total_events_est": total_events,
            "pct": round((processed / total_events) * 100, 2) if total_events else 0.0,
            "ev_per_s": ev_per_s,
            "ts": ts,
        }
        atomic_write_json(progress_path, payload)
        last_progress_ts = now
        last_progress_events = processed
        run_state["events_processed"] = processed

    write_progress("init", 0, start_ms)
    events_dir = settings.data_root / "events"
    events_dir.mkdir(parents=True, exist_ok=True)
    start_tag = start_dt.strftime("%Y%m%d")
    end_tag = end_dt.strftime("%Y%m%d")
    event_bin = events_dir / f"{request.symbol}_{start_tag}_{end_tag}_d{settings.depth_levels}.bin"
    run_state["event_bin"] = event_bin

    if event_bin.exists() and not event_bin_complete(event_bin):
        logger.warning("event_bin_incomplete rebuild path=%s", event_bin)
    if not event_bin.exists() or not event_bin_complete(event_bin):
        write_progress("build", 0, start_ms)
        last_build_emit = [time.perf_counter()]

        def build_cb(count: int) -> None:
            now = time.perf_counter()
            if now - last_build_emit[0] < 0.5 and count:
                return
            write_progress("build", count, int(time.time() * 1000))
            last_build_emit[0] = now

        try:
            count = build_event_bin_ms(
                settings,
                request.symbol,
                start_ms,
                end_ms,
                event_bin,
                progress_cb=build_cb,
                progress_every=250_000,
            )
            write_progress("build_complete", count, int(time.time() * 1000))
            if count == 0:
                run_state["status"] = "error"
                run_state["error"] = "No events found for requested range"
                write_progress("error", 0, int(time.time() * 1000))
                return
        except Exception as exc:
            run_state["status"] = "error"
            run_state["error"] = str(exc)
            write_progress("error", 0, int(time.time() * 1000))
            return

    bridge_proc = None
    if request.strategy_source:
        bridge_dir = run_dir / "bridge"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        bridge_config = {
            "bar_feed": str(bridge_dir / "bar_feed.jsonl"),
            "orders_out": str(bridge_dir / "orders.json"),
            "strategy_source": request.strategy_source,
            "params": request.params or {},
        }
        bridge_path = bridge_dir / "bridge.json"
        atomic_write_json(bridge_path, bridge_config)
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            [str(repo_root / "backend" / "py" / "src"), env.get("PYTHONPATH", "")]
        ).strip(os.pathsep)
        bridge_log = (bridge_dir / "bridge.log").open("a", encoding="utf-8")
        bridge_proc = subprocess.Popen(
            [sys.executable, "-m", "bmxbt.strategy_bridge", "--config", str(bridge_path)],
            cwd=repo_root,
            env=env,
            stdout=bridge_log,
            stderr=subprocess.STDOUT,
        )
        run_state["bridge_process"] = bridge_proc

    cmd = [
        str(cpp_engine),
        "--input",
        str(event_bin),
        "--output",
        str(run_dir),
        "--bar-interval-ms",
        str(bar_interval_ms),
        "--progress-interval-ms",
        str(request.progress_interval_ms),
        "--fees-bps",
        str(request.fees_bps),
        "--fill-model",
        str(request.fill_model),
        "--market-fill",
        str(request.market_fill),
        "--slippage-bps",
        str(request.slippage_bps),
        "--queue-alpha",
        str(request.queue_alpha),
        "--latency-ms",
        str(request.latency_ms),
        "--seed",
        str(request.seed),
        "--deterministic",
        str(bool(request.deterministic)).lower(),
        "--run-id",
        run_id,
    ]
    if os.getenv("BMXBT_CPP_MMAP", "1").lower() not in {"0", "false", "no"}:
        cmd.append("--mmap")
    if request.strategy_source:
        cmd += ["--python-bridge", str(run_dir / "bridge")]

    log_path = run_dir / "engine.log"
    log_handle = log_path.open("a", encoding="utf-8")
    proc = subprocess.Popen(cmd, cwd=repo_root, stdout=log_handle, stderr=subprocess.STDOUT)
    run_state["process"] = proc
    run_state["log_path"] = log_path

    started = time.perf_counter()
    proc.wait()
    elapsed = time.perf_counter() - started
    if bridge_proc and bridge_proc.poll() is None:
        try:
            bridge_proc.terminate()
        except Exception:
            pass

    if proc.returncode != 0:
        run_state["status"] = "error"
        run_state["error"] = f"C++ engine exit={proc.returncode}"
        return

    equity_rows = read_jsonl(run_dir / "equity.jsonl")
    blotter_rows = read_jsonl(run_dir / "blotter.jsonl")
    compute_drawdowns(equity_rows)
    positions = []
    if blotter_rows:
        portfolio = PortfolioState(cash=100_000.0)
        for row in blotter_rows:
            side_raw = str(row.get("side", "")).upper()
            side = 1 if side_raw == "BUY" else -1
            fill = Fill(
                order_id="cpp",
                ts=int(row.get("ts", 0)),
                side=side,
                qty=float(row.get("qty", 0.0)),
                price=float(row.get("price", 0.0)),
                fee=float(row.get("fee", 0.0)),
                liquidity="taker",
            )
            update = portfolio.apply_fill(fill)
            row["pnl"] = update["pnl"]
            row["position"] = update["position"]
            portfolio.mark(fill.price)
            positions.append(
                {
                    "ts": fill.ts,
                    "position_qty": portfolio.position.qty,
                    "avg_price": portfolio.position.avg_price,
                    "unrealized_pnl": portfolio.position.unrealized_pnl,
                }
            )
    trades = build_trades_from_fills(blotter_rows)
    metrics = compute_replay_metrics(equity_rows, trades, positions, bar_interval_ms)
    metrics_path = run_dir / "metrics.json"
    if metrics_path.exists():
        try:
            metrics_cpp = json.loads(metrics_path.read_text(encoding="utf-8"))
            if isinstance(metrics_cpp, dict):
                metrics = {**metrics_cpp, **metrics}
        except Exception:
            pass

    result_payload = {
        "run_id": run_id,
        "metrics": metrics,
        "equity": equity_rows,
        "blotter": blotter_rows,
        "trades": trades,
        "positions": positions,
        "risk_events": [],
    }
    atomic_write_json(run_dir / "result.json", result_payload)

    perf_path = run_dir / "perf.json"
    perf_payload = {}
    if perf_path.exists():
        try:
            perf_payload = json.loads(perf_path.read_text(encoding="utf-8"))
        except Exception:
            perf_payload = {}
    perf_payload.setdefault("engine", "cpp")
    perf_payload.setdefault("events_processed", len(equity_rows))
    perf_payload["elapsed_s"] = round(elapsed, 6)
    atomic_write_json(perf_path, perf_payload)

    run_state["result"] = result_payload
    run_state["status"] = "completed"
