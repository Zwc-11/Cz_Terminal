"""openInterest dataset pipeline tests (AUDIT.md Phase 11 / Phase 18 Stage 3)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from bmxbt.io.discover import lake_partition_path
from bmxbt.io.ingest import _normalize_open_interest
from bmxbt.io.sample import sample_open_interest
from bmxbt.io.scan import scan_lake_ts
from bmxbt.io.validate import validate_open_interest


def test_normalize_open_interest() -> None:
    raw = pl.DataFrame(
        {
            "create_time": [1000, 2000],
            "sum_open_interest": [12000.0, 12500.0],
            "sum_open_interest_value": [3.6e8, 3.75e8],
        }
    )
    norm = _normalize_open_interest(raw, "ms")
    assert norm.columns == ["ts", "open_interest", "open_interest_value"]
    assert norm.get_column("ts").to_list() == [1000, 2000]
    assert norm.get_column("open_interest").to_list() == [12000.0, 12500.0]


def test_validate_open_interest_dedup_and_quarantine() -> None:
    df = pl.DataFrame(
        {
            "ts": [1, 1, 2],
            "open_interest": [12000.0, 12000.0, -5.0],  # dup then negative
            "open_interest_value": [1.0, 1.0, 1.0],
        }
    )
    result = validate_open_interest(df)
    assert result.report["invalid_removed"] == 1  # negative OI
    assert result.report["duplicates_removed"] == 1
    assert result.clean.height == 1
    assert result.clean.get_column("ts").to_list() == [1]


def test_open_interest_queryable_from_lake(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    day = date(2025, 1, 1)
    part = lake_partition_path(lake_root, "openInterest", "BTCUSDT", day)
    part.mkdir(parents=True)
    sample_open_interest(day).write_parquet(part / "part-0000.parquet")

    lf = scan_lake_ts(lake_root, "openInterest", "BTCUSDT", "2024-12-31", "2025-01-03")
    assert lf is not None
    df = lf.collect()
    assert df.height == 24  # hourly, full day captured by the wide range
    assert "open_interest" in df.columns
    assert df.get_column("open_interest").min() >= 0
