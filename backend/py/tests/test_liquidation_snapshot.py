"""liquidationSnapshot dataset pipeline tests (AUDIT.md Phase 11 / Phase 18 Stage 3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from bmxbt.io.discover import lake_partition_path
from bmxbt.io.ingest import _normalize_liquidation
from bmxbt.io.sample import sample_liquidation_snapshot
from bmxbt.io.scan import scan_lake_ts
from bmxbt.io.validate import validate_liquidation


def test_normalize_liquidation() -> None:
    raw = pl.DataFrame(
        {
            "time": [1000, 2000],
            "side": ["SELL", "BUY"],
            "average_price": [30000.0, 30010.0],
            "original_quantity": [1.5, 0.25],
        }
    )
    norm = _normalize_liquidation(raw, "ms")
    assert norm.columns == ["ts", "side", "price", "qty"]
    assert norm.get_column("side").to_list() == [-1, 1]
    assert norm.get_column("price").to_list() == [30000.0, 30010.0]


def test_validate_liquidation_quarantine_and_dedup() -> None:
    df = pl.DataFrame(
        {
            "ts": [1, 1, 2],
            "side": [1, 1, -1],
            "price": [100.0, 100.0, 0.0],  # row 3 price 0 -> invalid
            "qty": [1.0, 1.0, 1.0],
        }
    )
    result = validate_liquidation(df)
    assert result.report["dataset"] == "liquidationSnapshot"
    assert result.report["invalid_removed"] == 1
    assert result.report["duplicates_removed"] == 1
    assert result.clean.height == 1


def test_liquidation_queryable_from_lake(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    day = date(2025, 1, 1)
    part = lake_partition_path(lake_root, "liquidationSnapshot", "BTCUSDT", day)
    part.mkdir(parents=True)
    sample_liquidation_snapshot(day).write_parquet(part / "part-0000.parquet")

    lf = scan_lake_ts(lake_root, "liquidationSnapshot", "BTCUSDT", "2024-12-31", "2025-01-03")
    assert lf is not None
    df = lf.collect()
    assert df.height == 12
    assert {"ts", "side", "price", "qty"}.issubset(set(df.columns))
    assert df.get_column("price").min() > 0
