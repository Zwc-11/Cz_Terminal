from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import uuid
from typing import Any, Dict, Iterator

from bmxbt.config import load_settings
from bmxbt.engine.replay import (
    MarketReplayEngine,
    ReplayConfig,
    FillModel,
    MarketFillModel,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    load_python_strategy,
)
from bmxbt.engine.replay.perf import PerfTracker
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload)
    for attempt in range(3):
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(data, encoding="utf-8")
        try:
            tmp.replace(path)
            return
        except PermissionError:
            try:
                path.write_text(data, encoding="utf-8")
                return
            except PermissionError:
                time.sleep(0.02 * (attempt + 1))
    path.write_text(data, encoding="utf-8")


def _load_config(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Config JSON must be an object")
    return data


def _timed_iter(iterator: Iterator[object], perf: PerfTracker) -> Iterator[object]:
    while True:
        t0 = time.perf_counter()
        try:
            item = next(iterator)
        except StopIteration:
            return
        perf.mark_decode(time.perf_counter() - t0)
        yield item


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay engine CLI (Python scaffolding)")
    parser.add_argument("--config", required=True, help="Path to JSON replay config")
    parser.add_argument("--run-id", default="", help="Run id override")
    parser.add_argument("--output-dir", default="", help="Output directory override")
    args = parser.parse_args()

    settings = load_settings()
    cfg_path = Path(args.config)
    cfg = _load_config(cfg_path)
    run_id = args.run_id or cfg.get("run_id") or f"REPLAY-{uuid.uuid4().hex[:8]}"
    out_dir = Path(args.output_dir) if args.output_dir else settings.data_root / "runs" / run_id
    progress_path = out_dir / "progress.json"
    perf_path = out_dir / "perf.json"
    result_path = out_dir / "result.json"

    symbol = cfg.get("symbol", "BTCUSDT")
    start = cfg.get("start", "")
    end = cfg.get("end", "")
    bar_interval = cfg.get("bar_interval", "1m")
    params = cfg.get("params", {}) or {}
    strategy_source = cfg.get("strategy_source", "")
    fees_bps = float(cfg.get("fees_bps", 2.0))
    maker_fee_bps = cfg.get("maker_fee_bps")
    taker_fee_bps = cfg.get("taker_fee_bps")
    fill_model = cfg.get("fill_model", "conservative")
    market_fill = cfg.get("market_fill", "depth")
    slippage_bps = float(cfg.get("slippage_bps", 0.0))
    queue_alpha = float(cfg.get("queue_alpha", 0.6))
    latency_ms = int(cfg.get("latency_ms", 0))
    seed = int(cfg.get("seed", 42))
    deterministic = bool(cfg.get("deterministic", True))
    max_equity_points = int(cfg.get("max_equity_points", 2000))
    progress_interval_ms = int(cfg.get("progress_interval_ms", 200))
    risk_enabled = bool(cfg.get("risk_enabled", False))
    risk_limits = cfg.get("risk_limits", {}) or {}

    start_dt, end_dt = parse_datetime_range(start, end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    stats = estimate_event_counts(settings, symbol, start_ms, end_ms)

    try:
        fill_model_value = FillModel(fill_model)
    except Exception:
        fill_model_value = FillModel.CONSERVATIVE

    try:
        market_fill_value = MarketFillModel(market_fill)
    except Exception:
        market_fill_value = MarketFillModel.DEPTH

    config = ReplayConfig(
        symbol=symbol,
        start_ts=start_ms,
        end_ts=end_ms,
        depth_levels=settings.depth_levels,
        fees_bps=fees_bps,
        maker_fee_bps=maker_fee_bps,
        taker_fee_bps=taker_fee_bps,
        fill_model=fill_model_value,
        market_fill=market_fill_value,
        slippage_bps=slippage_bps,
        queue_alpha=queue_alpha,
        latency_ms=latency_ms,
        seed=seed,
        deterministic=deterministic,
        bar_interval_ms=parse_tf_to_ms(bar_interval) if bar_interval else None,
        max_equity_points=max_equity_points,
        progress_interval_ms=progress_interval_ms,
        risk_enabled=risk_enabled,
        risk_limits=risk_limits,
    )

    perf = PerfTracker()
    total_events = stats.trades + stats.snapshots
    last_progress_ts = time.perf_counter()
    last_progress_events = 0
    progress_interval_s = max(progress_interval_ms / 1000.0, 0.05)

    def write_progress(events: int, ts: int, stage: str) -> None:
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
        _atomic_write_json(progress_path, payload)
        perf.mark_sink(time.perf_counter() - t0)
        perf.mark_progress_write()
        last_progress_ts = now
        last_progress_events = events

    strategy = load_python_strategy(strategy_source, params) if strategy_source else None
    trades_iter = _timed_iter(iter_trade_events(settings, symbol, start_ms, end_ms), perf)
    snapshots_iter = _timed_iter(iter_snapshot_events(settings, symbol, start_ms, end_ms), perf)
    engine = MarketReplayEngine(config, trades_iter, snapshots_iter, stats=stats, strategy=strategy, perf=perf)

    def emit(payload: Dict[str, Any]) -> None:
        if payload.get("type") == "progress":
            write_progress(int(payload.get("events", 0)), int(payload.get("ts", 0)), "replay")

    write_progress(0, start_ms, "init")
    try:
        result = engine.run(emit=emit)
    except Exception as exc:
        write_progress(perf.events_processed, int(time.time() * 1000), "error")
        perf.finish()
        _atomic_write_json(perf_path, perf.to_dict())
        raise SystemExit(f"[replay] failed: {exc}") from exc

    write_progress(result.events_processed, int(time.time() * 1000), "complete")
    perf.finish()
    _atomic_write_json(perf_path, perf.to_dict())

    result_payload = {
        "run_id": run_id,
        "metrics": result.metrics,
        "equity": result.equity,
        "blotter": result.blotter,
        "trades": result.trades,
        "positions": result.positions,
        "risk_events": result.risk_events,
    }
    _atomic_write_json(result_path, result_payload)
    print(f"[replay] done run_id={run_id} events={result.events_processed}")


if __name__ == "__main__":
    main()
