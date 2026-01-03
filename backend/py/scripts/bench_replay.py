from __future__ import annotations

import argparse
import time

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from bmxbt.config import load_settings
from bmxbt.engine.replay.engine import MarketReplayEngine, ReplayConfig
from bmxbt.engine.replay.event_stream import estimate_event_counts, iter_snapshot_events, iter_trade_events
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark replay engine throughput")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--bar-interval", default="1m")
    args = parser.parse_args()

    settings = load_settings()
    start_dt, end_dt = parse_datetime_range(args.start, args.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    stats = estimate_event_counts(settings, args.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(args.bar_interval)

    trades_iter = iter_trade_events(settings, args.symbol, start_ms, end_ms)
    snapshots_iter = iter_snapshot_events(settings, args.symbol, start_ms, end_ms)
    config = ReplayConfig(
        symbol=args.symbol,
        start_ts=start_ms,
        end_ts=end_ms,
        depth_levels=settings.depth_levels,
        bar_interval_ms=bar_interval_ms,
    )
    engine = MarketReplayEngine(config, trades_iter, snapshots_iter, stats=stats, strategy=None)

    started = time.time()
    result = engine.run()
    elapsed = max(time.time() - started, 1e-9)
    events_total = stats.trades + stats.snapshots
    eps = events_total / elapsed if events_total else 0.0

    print(f"Events: {events_total}")
    print(f"Elapsed: {elapsed:.2f}s")
    print(f"Events/sec: {eps:.2f}")
    print(f"Equity points: {len(result.equity)}")


if __name__ == "__main__":
    main()
