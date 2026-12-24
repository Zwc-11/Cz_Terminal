from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable, Optional

import polars as pl

from bmxbt.config import Settings
from bmxbt.io.discover import list_lake_partitions
from bmxbt.logging_utils import get_logger
from bmxbt.utils import day_bounds_ms, parse_tf_to_ms, parse_datetime_range, to_ms


logger = get_logger(__name__)


def _bars_from_trades(
    df: pl.DataFrame,
    tf_ms: int,
    start_ms: int,
    end_ms: int,
    previous_close: Optional[float] = None,
) -> pl.DataFrame:
    """One bar per interval. An interval without a trade stands still at the last price.

    Before the first trade that is ``previous_close``, the last price of the day before. Without
    one there is no price yet and no bar: filling the gap with the first trade that comes later
    would show a strategy a price from its future.
    """
    if df.is_empty():
        return pl.DataFrame(
            {
                "bar_ts": [],
                "open": [],
                "high": [],
                "low": [],
                "close": [],
                "volume": [],
                "trade_count": [],
            }
        )
    df = df.sort("ts").with_columns((pl.col("ts") // tf_ms * tf_ms).alias("bar_ts"))
    active = (
        df.group_by("bar_ts", maintain_order=True)
        .agg(
            [
                pl.col("price").first().alias("open"),
                pl.col("price").max().alias("high"),
                pl.col("price").min().alias("low"),
                pl.col("price").last().alias("close"),
                pl.col("qty").sum().alias("volume"),
                pl.len().alias("trade_count"),
            ]
        )
        .sort("bar_ts")
    )
    full_index = pl.DataFrame(
        {"bar_ts": list(range(start_ms, end_ms + 1, tf_ms))}
    )
    bars = full_index.join(active, on="bar_ts", how="left", coalesce=True)
    bars = bars.with_columns(
        [
            pl.col("close").fill_null(strategy="forward").fill_null(pl.lit(previous_close, pl.Float64)),
            pl.col("volume").fill_null(0.0),
            pl.col("trade_count").fill_null(0),
        ]
    ).filter(pl.col("close").is_not_null())
    bars = bars.with_columns(
        [
            pl.when(pl.col("open").is_null()).then(pl.col("close")).otherwise(pl.col("open")).alias("open"),
            pl.when(pl.col("high").is_null()).then(pl.col("close")).otherwise(pl.col("high")).alias("high"),
            pl.when(pl.col("low").is_null()).then(pl.col("close")).otherwise(pl.col("low")).alias("low"),
        ]
    )
    # Bars before the first trade have no price yet. They used to be filled with the first later
    # price, which put a future price into the past.
    return bars.filter(pl.col("close").is_not_null())


def _resample_bars(df: pl.DataFrame, tf_ms: int) -> pl.DataFrame:
    if df.is_empty():
        return df
    df = df.sort("bar_ts").with_columns((pl.col("bar_ts") // tf_ms * tf_ms).alias("bar_ts"))
    bars = (
        df.group_by("bar_ts", maintain_order=True)
        .agg(
            [
                pl.col("open").first().alias("open"),
                pl.col("high").max().alias("high"),
                pl.col("low").min().alias("low"),
                pl.col("close").last().alias("close"),
                pl.col("volume").sum().alias("volume"),
                pl.col("trade_count").sum().alias("trade_count"),
            ]
        )
        .sort("bar_ts")
    )
    return bars


def _bars_cache_path(
    cache_root: Path, symbol: str, tf: str, year: int, day: date
) -> Path:
    base = cache_root / "bars" / f"symbol={symbol}" / f"tf={tf}" / f"year={year}"
    base.mkdir(parents=True, exist_ok=True)
    return base / f"part-{day.isoformat()}.parquet"


def build_bars(
    settings: Settings,
    symbol: str,
    year: int,
    base_tf: str,
    tfs: Iterable[str],
    overwrite: bool = False,
) -> None:
    base_tf_ms = parse_tf_to_ms(base_tf)
    tfs = [tf for tf in tfs if tf != base_tf]
    partitions = sorted(list_lake_partitions(settings.lake_root, "aggTrades", symbol, year))
    previous_close: Optional[float] = None
    for partition in partitions:
        date_str = partition.name.split("date=")[-1]
        day = date.fromisoformat(date_str)
        base_path = _bars_cache_path(
            settings.cache_root, symbol, base_tf, year, day
        )
        base_exists = base_path.exists() and not overwrite
        tf_paths = {
            tf: _bars_cache_path(settings.cache_root, symbol, tf, year, day)
            for tf in tfs
        }
        if base_exists and all(path.exists() for path in tf_paths.values()):
            previous_close = _last_close(pl.read_parquet(base_path), previous_close)
            continue
        if base_exists:
            base_bars = pl.read_parquet(base_path)
        else:
            parquet_paths = list(partition.glob("*.parquet"))
            if not parquet_paths:
                continue
            df = pl.read_parquet(parquet_paths)
            start_ms, end_ms = day_bounds_ms(day, base_tf_ms)
            base_bars = _bars_from_trades(df, base_tf_ms, start_ms, end_ms, previous_close)
            if base_tf_ms == 1000:
                expected = 86_400_000 // base_tf_ms
                if base_bars.height < int(expected * 0.9):
                    raise ValueError(
                        "1s bars count too low; check raw data discovery and ingestion."
                    )
            base_bars.write_parquet(base_path)
            logger.info(
                "bars_base_done symbol=%s date=%s tf=%s rows=%s",
                symbol,
                day.isoformat(),
                base_tf,
                base_bars.height,
            )
        previous_close = _last_close(base_bars, previous_close)
        for tf in tfs:
            tf_path = tf_paths[tf]
            if tf_path.exists():
                continue
            tf_ms = parse_tf_to_ms(tf)
            resampled = _resample_bars(base_bars, tf_ms)
            resampled.write_parquet(tf_path)
            logger.info(
                "bars_resample_done symbol=%s date=%s tf=%s rows=%s",
                symbol,
                day.isoformat(),
                tf,
                resampled.height,
            )


def _last_close(bars: pl.DataFrame, otherwise: Optional[float]) -> Optional[float]:
    return otherwise if bars.is_empty() else float(bars.sort("bar_ts").get_column("close")[-1])


def load_bars_cache(
    cache_root: Path,
    symbol: str,
    tf: str,
    start: str,
    end: str,
) -> Optional[pl.DataFrame]:
    start_dt, end_dt = parse_datetime_range(start, end)
    years = range(start_dt.year, end_dt.year + 1)
    paths = []
    for year in years:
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
    df = pl.scan_parquet(paths).collect()
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    return df.filter((pl.col("bar_ts") >= start_ms) & (pl.col("bar_ts") <= end_ms))
