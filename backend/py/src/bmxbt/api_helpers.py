from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import polars as pl

from bmxbt.io.coverage import coverage_summary
from bmxbt.io.scan import scan_lake_ts
from bmxbt.utils import parse_tf_to_ms


def _coerce_dt(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _to_ms(dt: datetime) -> int:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def resolve_default_range(lake_root: Path, symbol: str) -> Tuple[datetime, datetime]:
    coverage = coverage_summary(lake_root, symbol=symbol)
    if coverage.is_empty():
        raise FileNotFoundError("Coverage index is empty. Ingest data first.")
    latest = coverage.sort("date").get_column("date").tail(1).item()
    last_day = datetime.fromisoformat(latest).replace(tzinfo=timezone.utc)
    end_dt = last_day + timedelta(days=1)
    start_dt = end_dt - timedelta(days=30)
    return start_dt, end_dt


def _resolve_range(
    lake_root: Path, symbol: str, start: Optional[str], end: Optional[str]
) -> Tuple[datetime, datetime]:
    if not start or not end:
        return resolve_default_range(lake_root, symbol)
    start_dt = _coerce_dt(start)
    end_dt = _coerce_dt(end)
    if len(end) == 10:
        end_dt = end_dt + timedelta(days=1)
    return start_dt, end_dt


def _load_bars_cache(
    cache_root: Path,
    symbol: str,
    tf: str,
    start_dt: datetime,
    end_dt: datetime,
) -> Optional[pl.DataFrame]:
    start_year = start_dt.year
    end_year = end_dt.year
    paths = []
    for year in range(start_year, end_year + 1):
        base = (
            cache_root
            / "bars"
            / f"symbol={symbol}"
            / f"tf={tf}"
            / f"year={year}"
        )
        if base.exists():
            for part in base.glob("part-*.parquet"):
                paths.append(str(part))
    if not paths:
        return None
    start_ms = _to_ms(start_dt)
    end_ms = _to_ms(end_dt)
    df = pl.scan_parquet(paths).filter(
        (pl.col("bar_ts") >= start_ms) & (pl.col("bar_ts") < end_ms)
    )
    collected = df.collect()
    return collected.select(["bar_ts", "open", "high", "low", "close", "volume"]).sort("bar_ts")


def _resample_klines(df: pl.DataFrame, tf_ms: int) -> pl.DataFrame:
    if df.is_empty():
        return df
    df = df.sort("ts").with_columns((pl.col("ts") // tf_ms * tf_ms).alias("bar_ts"))
    return (
        df.group_by("bar_ts", maintain_order=True)
        .agg(
            [
                pl.col("open").first().alias("open"),
                pl.col("high").max().alias("high"),
                pl.col("low").min().alias("low"),
                pl.col("close").last().alias("close"),
                pl.col("volume").sum().alias("volume"),
            ]
        )
        .sort("bar_ts")
        .rename({"bar_ts": "ts"})
    )


def _load_klines_lake(
    lake_root: Path,
    dataset_name: str,
    symbol: str,
    tf: str,
    start_dt: datetime,
    end_dt: datetime,
) -> Optional[pl.DataFrame]:
    columns = ["ts", "open", "high", "low", "close", "volume", "interval"]
    lf = scan_lake_ts(
        lake_root, dataset_name, symbol, start_dt, end_dt, columns=columns
    )
    if lf is None:
        return None
    df = lf.collect().sort("ts")
    if "interval" in df.columns:
        filtered = df.filter(pl.col("interval") == tf)
        if not filtered.is_empty():
            df = filtered
        df = df.drop("interval")
    tf_ms = parse_tf_to_ms(tf)
    return _resample_klines(df, tf_ms)


@lru_cache(maxsize=8)
def _cached_market_bars(
    cache_root_str: str,
    lake_root_str: str,
    symbol: str,
    start_iso: str,
    end_iso: str,
    tf: str,
) -> Tuple[pl.DataFrame, str]:
    cache_root = Path(cache_root_str)
    lake_root = Path(lake_root_str)
    start_dt = _coerce_dt(start_iso)
    end_dt = _coerce_dt(end_iso)
    cached = _load_bars_cache(cache_root, symbol, tf, start_dt, end_dt)
    if cached is not None and not cached.is_empty():
        df = cached.rename({"bar_ts": "ts"})
        return df, "cache"
    # Try indexPriceKlines first, then regular klines
    for dataset_name in ("indexPriceKlines", "klines"):
        klines = _load_klines_lake(lake_root, dataset_name, symbol, tf, start_dt, end_dt)
        if klines is not None and not klines.is_empty():
            return klines, dataset_name
    return pl.DataFrame(
        {"ts": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
    ), "empty"


def load_market_bars(
    cache_root: Path,
    lake_root: Path,
    symbol: str,
    tf: str,
    start: Optional[str],
    end: Optional[str],
) -> Tuple[pl.DataFrame, Dict[str, Any]]:
    start_dt, end_dt = _resolve_range(lake_root, symbol, start, end)
    df, source = _cached_market_bars(
        str(cache_root),
        str(lake_root),
        symbol,
        start_dt.isoformat(),
        end_dt.isoformat(),
        tf,
    )
    meta = {
        "source": source,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
    }
    return df, meta
