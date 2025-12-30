from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable, Optional

import polars as pl

from bmxbt.utils import date_range


def coverage_path(lake_root: Path) -> Path:
    return lake_root / "_coverage" / "coverage.parquet"


def read_coverage(lake_root: Path) -> pl.DataFrame:
    path = coverage_path(lake_root)
    if not path.exists():
        return pl.DataFrame(
            {
                "dataset": [],
                "symbol": [],
                "date": [],
                "rows": [],
                "min_ts": [],
                "max_ts": [],
                "file_hash": [],
                "is_complete": [],
            }
        )
    return pl.read_parquet(path)


def write_coverage(
    lake_root: Path,
    dataset: str,
    symbol: str,
    day: date,
    rows: int,
    min_ts: int,
    max_ts: int,
    file_hash: str,
    is_complete: bool,
) -> None:
    path = coverage_path(lake_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    df = read_coverage(lake_root)
    updated = df.filter(
        ~(
            (pl.col("dataset") == dataset)
            & (pl.col("symbol") == symbol)
            & (pl.col("date") == day.isoformat())
        )
    )
    row = pl.DataFrame(
        {
            "dataset": [dataset],
            "symbol": [symbol],
            "date": [day.isoformat()],
            "rows": [rows],
            "min_ts": [min_ts],
            "max_ts": [max_ts],
            "file_hash": [file_hash],
            "is_complete": [is_complete],
        }
    )
    pl.concat([updated, row], how="vertical_relaxed").write_parquet(path)


def coverage_summary(
    lake_root: Path,
    dataset: Optional[str] = None,
    symbol: Optional[str] = None,
    year: Optional[int] = None,
) -> pl.DataFrame:
    df = read_coverage(lake_root)
    if dataset:
        df = df.filter(pl.col("dataset") == dataset)
    if symbol:
        df = df.filter(pl.col("symbol") == symbol)
    if year:
        df = df.filter(pl.col("date").str.starts_with(f"{year}-"))
    return df.sort(["dataset", "symbol", "date"])


def missing_days(
    lake_root: Path, dataset: str, symbol: str, year: int
) -> list[str]:
    df = coverage_summary(lake_root, dataset=dataset, symbol=symbol, year=year)
    existing = set(df.get_column("date").to_list())
    start = date(year, 1, 1)
    end = date(year, 12, 31)
    missing = []
    for day in date_range(start, end):
        day_str = day.isoformat()
        if day_str not in existing:
            missing.append(day_str)
    return missing
