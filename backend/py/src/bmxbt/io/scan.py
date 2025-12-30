from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import List, Optional

import polars as pl

from bmxbt.utils import parse_date, parse_datetime_range, date_range, to_ms
from bmxbt.io.discover import lake_partition_path


def _coerce_date(value: date | str) -> date:
    if isinstance(value, date):
        return value
    return parse_date(value)


def _coerce_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return value
    return parse_datetime_range(value, value)[0]


def scan_lake(
    lake_root: Path,
    dataset: str,
    symbol: str,
    start: date | str,
    end: date | str,
    columns: Optional[List[str]] = None,
) -> Optional[pl.LazyFrame]:
    start_date = _coerce_date(start)
    end_date = _coerce_date(end)
    paths = []
    for day in date_range(start_date, end_date):
        path = lake_partition_path(lake_root, dataset, symbol, day)
        if path.exists():
            for part in path.glob("*.parquet"):
                paths.append(str(part))
    if not paths:
        return None
    lf = pl.scan_parquet(paths)
    if columns:
        lf = lf.select(columns)
    return lf


def scan_lake_ts(
    lake_root: Path,
    dataset: str,
    symbol: str,
    start: datetime | str,
    end: datetime | str,
    columns: Optional[List[str]] = None,
) -> Optional[pl.LazyFrame]:
    start_dt, end_dt = parse_datetime_range(start, end)
    start_date = start_dt.date()
    end_date = end_dt.date()
    lf = scan_lake(lake_root, dataset, symbol, start_date, end_date, columns=columns)
    if lf is None:
        return None
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    return lf.filter((pl.col("ts") >= start_ms) & (pl.col("ts") <= end_ms))
