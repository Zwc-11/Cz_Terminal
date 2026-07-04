"""Regression: scan_lake_ts must query the lake in UTC (AUDIT.md Phase 4 #16).

Before the utils.to_ms fix, a date-only bound like "2025-06-15" was interpreted in
local time, so a same-day query clipped the first (UTC-offset) hours of the day.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl

from bmxbt.io.discover import lake_partition_path
from bmxbt.io.scan import scan_lake_ts
from bmxbt.utils import to_ms


def test_to_ms_treats_naive_as_utc() -> None:
    naive = datetime(2025, 1, 1)  # naive == UTC midnight, not local
    aware = datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert to_ms(naive) == to_ms(aware)


def test_scan_lake_ts_captures_full_utc_day(tmp_path: Path) -> None:
    lake_root = tmp_path / "lake"
    day = date(2025, 6, 15)  # summer -> EDT (UTC-4) makes the old bug clip 4 hours
    part = lake_partition_path(lake_root, "openInterest", "BTCUSDT", day)
    part.mkdir(parents=True)
    base = int(datetime(2025, 6, 15, tzinfo=timezone.utc).timestamp() * 1000)
    ts = [base + hour * 3_600_000 for hour in range(24)]
    pl.DataFrame(
        {"ts": ts, "open_interest": [1.0] * 24, "open_interest_value": [1.0] * 24}
    ).write_parquet(part / "part-0000.parquet")

    # A same-day date-string query must return all 24 UTC hours, not clip the
    # first offset-hours to local midnight.
    lf = scan_lake_ts(lake_root, "openInterest", "BTCUSDT", "2025-06-15", "2025-06-15")
    assert lf is not None
    assert lf.collect().height == 24
