"""fundingRate dataset pipeline tests (AUDIT.md Phase 11 / Phase 18 Stage 3).

Connects the Stage 2 funding accrual engine to lake-sourced funding data.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import pytest

from bmxbt.config import Settings
from bmxbt.engine.replay.engine import MarketReplayEngine, load_python_strategy
from bmxbt.engine.replay.event_stream import iter_funding_events
from bmxbt.engine.replay.models import ReplayConfig, SnapshotEvent, TradeEvent
from bmxbt.io.discover import lake_partition_path
from bmxbt.io.ingest import _normalize_funding_rate
from bmxbt.io.sample import sample_funding_rate
from bmxbt.io.validate import validate_funding_rate


def test_normalize_funding_rate() -> None:
    raw = pl.DataFrame({"calc_time": [1000, 2000], "last_funding_rate": [0.0001, -0.0002]})
    norm = _normalize_funding_rate(raw, "ms")
    assert norm.columns == ["ts", "rate"]
    assert norm.get_column("ts").to_list() == [1000, 2000]
    assert norm.get_column("rate").to_list() == [0.0001, -0.0002]


def test_validate_funding_rate_dedups_by_ts() -> None:
    df = pl.DataFrame({"ts": [1, 1, 2], "rate": [0.001, 0.001, -0.001]})
    result = validate_funding_rate(df)
    assert result.report["duplicates_removed"] == 1
    assert result.clean.height == 2
    assert result.report["monotonic"] is True


def test_iter_funding_events_reads_sample_from_lake(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    day = date(2025, 1, 1)
    expected = sample_funding_rate(day)
    part = lake_partition_path(lake_root, "fundingRate", "BTCUSDT", day)
    part.mkdir(parents=True)
    expected.write_parquet(part / "part-0000.parquet")

    settings = Settings(
        data_root=tmp_path, raw_root=tmp_path / "raw", lake_root=lake_root, cache_root=tmp_path / "cache"
    )
    base = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    events = list(iter_funding_events(settings, "BTCUSDT", base, base + 86_400_000 - 1))

    assert len(events) == 3  # 8h cadence
    assert [e.ts for e in events] == expected.get_column("ts").to_list()
    assert [e.rate for e in events] == expected.get_column("rate").to_list()


def test_lake_funding_feeds_engine(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    day = date(2025, 1, 1)
    base = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    part = lake_partition_path(lake_root, "fundingRate", "BTCUSDT", day)
    part.mkdir(parents=True)
    # Two settlements, both after the position opens and while mark==100.
    pl.DataFrame({"ts": [base + 100_000, base + 200_000], "rate": [0.001, 0.001]}).write_parquet(
        part / "part-0000.parquet"
    )
    settings = Settings(
        data_root=tmp_path, raw_root=tmp_path / "raw", lake_root=lake_root, cache_root=tmp_path / "cache"
    )
    start_ms, end_ms = base, base + 300_000
    funding = iter_funding_events(settings, "BTCUSDT", start_ms, end_ms)

    snapshots = iter(
        [
            SnapshotEvent(ts=base, bids=[(99.0, 10.0)], asks=[(100.0, 10.0)]),
            SnapshotEvent(ts=base + 20, bids=[(99.0, 10.0)], asks=[(100.0, 10.0)]),
        ]
    )
    trades = iter([TradeEvent(ts=base + 10, price=100.0, qty=1.0, side=1)])
    strategy = load_python_strategy(
        'state = {"b": False}\n'
        "def on_trade(event, market, portfolio, orders):\n"
        '    if not state["b"]:\n'
        "        orders.buy_market(1.0)\n"
        '        state["b"] = True\n'
    )
    config = ReplayConfig(symbol="BTCUSDT", start_ts=start_ms, end_ts=end_ms)
    engine = MarketReplayEngine(config, trades, snapshots, strategy=strategy, funding=funding)
    engine.run()

    assert engine.portfolio.position.qty == pytest.approx(1.0)
    # 1.0 qty * 100 mark * (0.001 + 0.001) = 0.2 accrued from lake funding.
    assert engine.portfolio.funding_paid == pytest.approx(0.2)
