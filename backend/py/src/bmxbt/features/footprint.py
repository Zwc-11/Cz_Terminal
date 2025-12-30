from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

import polars as pl

from bmxbt.config import Settings
from bmxbt.io.discover import list_lake_partitions
from bmxbt.logging_utils import get_logger
from bmxbt.utils import parse_tf_to_ms, parse_datetime_range, to_ms


logger = get_logger(__name__)

try:
    import numpy as np
    import bmxbt_rs  # type: ignore

    _RUST_AVAILABLE = True
except Exception:
    np = None
    bmxbt_rs = None
    _RUST_AVAILABLE = False


def _footprint_fallback(
    df: pl.DataFrame, tf_ms: int, tick_size: float
) -> pl.DataFrame:
    if df.is_empty():
        return pl.DataFrame(
            {
                "bar_ts": [],
                "price_level": [],
                "bid_vol": [],
                "ask_vol": [],
            }
        )
    df = df.with_columns(
        [
            (pl.col("ts") // tf_ms * tf_ms).alias("bar_ts"),
            (pl.col("price") / tick_size)
            .round(0)
            .cast(pl.Int64)
            .alias("level_idx"),
        ]
    ).with_columns((pl.col("level_idx") * tick_size).alias("price_level"))
    agg = df.group_by(["bar_ts", "price_level"]).agg(
        [
            pl.when(pl.col("side") == -1)
            .then(pl.col("qty"))
            .otherwise(0.0)
            .sum()
            .alias("bid_vol"),
            pl.when(pl.col("side") == 1)
            .then(pl.col("qty"))
            .otherwise(0.0)
            .sum()
            .alias("ask_vol"),
            pl.when(pl.col("side") == -1)
            .then(1)
            .otherwise(0)
            .sum()
            .cast(pl.Int64)
            .alias("bid_count"),
            pl.when(pl.col("side") == 1)
            .then(1)
            .otherwise(0)
            .sum()
            .cast(pl.Int64)
            .alias("ask_count"),
        ]
    )
    return agg.sort(["bar_ts", "price_level"])


def _footprint_rust(
    df: pl.DataFrame, tf_ms: int, tick_size: float
) -> pl.DataFrame:
    if not _RUST_AVAILABLE:
        return _footprint_fallback(df, tf_ms, tick_size)
    ts = df.get_column("ts").to_numpy()
    price = df.get_column("price").to_numpy()
    qty = df.get_column("qty").to_numpy()
    side = df.get_column("side").to_numpy()
    result = bmxbt_rs.build_footprint(ts, price, qty, side, tf_ms, tick_size)
    if len(result) == 4:
        bar_ts, price_level, bid_vol, ask_vol = result
        return pl.DataFrame(
            {
                "bar_ts": bar_ts,
                "price_level": price_level,
                "bid_vol": bid_vol,
                "ask_vol": ask_vol,
            }
        ).sort(["bar_ts", "price_level"])
    bar_ts, price_level, bid_vol, ask_vol, bid_count, ask_count = result
    return pl.DataFrame(
        {
            "bar_ts": bar_ts,
            "price_level": price_level,
            "bid_vol": bid_vol,
            "ask_vol": ask_vol,
            "bid_count": bid_count,
            "ask_count": ask_count,
        }
    ).sort(["bar_ts", "price_level"])


def build_footprint(
    df: pl.DataFrame, tf: str, tick_size: float, use_rust: bool = True
) -> pl.DataFrame:
    tf_ms = parse_tf_to_ms(tf)
    if use_rust and _RUST_AVAILABLE:
        return _footprint_rust(df, tf_ms, tick_size)
    return _footprint_fallback(df, tf_ms, tick_size)


def _footprint_cache_path(
    cache_root: Path, symbol: str, tf: str, tick_size: float, year: int, day: date
) -> Path:
    base = (
        cache_root
        / "footprint"
        / f"symbol={symbol}"
        / f"tf={tf}"
        / f"tick={tick_size}"
        / f"year={year}"
    )
    base.mkdir(parents=True, exist_ok=True)
    return base / f"part-{day.isoformat()}.parquet"


def build_footprint_cache(
    settings: Settings,
    symbol: str,
    year: int,
    tf: str,
    tick_size: float,
    use_rust: bool = True,
    overwrite: bool = False,
) -> None:
    partitions = list_lake_partitions(settings.lake_root, "aggTrades", symbol, year)
    for partition in partitions:
        date_str = partition.name.split("date=")[-1]
        day = date.fromisoformat(date_str)
        out_path = _footprint_cache_path(
            settings.cache_root, symbol, tf, tick_size, year, day
        )
        if out_path.exists() and not overwrite:
            continue
        parquet_paths = list(partition.glob("*.parquet"))
        if not parquet_paths:
            continue
        df = pl.read_parquet(parquet_paths)
        footprint = build_footprint(df, tf, tick_size, use_rust=use_rust)
        footprint.write_parquet(out_path)
        logger.info(
            "footprint_done symbol=%s date=%s tf=%s rows=%s",
            symbol,
            day.isoformat(),
            tf,
            footprint.height,
        )


def load_footprint_cache(
    cache_root: Path,
    symbol: str,
    tf: str,
    tick_size: float,
    start: str,
    end: str,
) -> Optional[pl.DataFrame]:
    start_dt, end_dt = parse_datetime_range(start, end)
    years = range(start_dt.year, end_dt.year + 1)
    paths = []
    for year in years:
        base = (
            cache_root
            / "footprint"
            / f"symbol={symbol}"
            / f"tf={tf}"
            / f"tick={tick_size}"
            / f"year={year}"
        )
        if base.exists():
            for part in base.glob("part-*.parquet"):
                paths.append(str(part))
    if not paths:
        return None
    df = pl.scan_parquet(paths).collect()
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    return df.filter((pl.col("bar_ts") >= start_ms) & (pl.col("bar_ts") <= end_ms))
