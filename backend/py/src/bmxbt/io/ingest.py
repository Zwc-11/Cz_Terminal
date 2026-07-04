from __future__ import annotations

from datetime import date
from pathlib import Path
import io
import json
import re
import zipfile

import polars as pl

from bmxbt.config import Settings
from bmxbt.io.coverage import write_coverage
from bmxbt.io.discover import discover_raw_files, lake_partition_path
from bmxbt.io.sample import (
    sample_book_depth,
    sample_funding_rate,
    sample_index_price_klines,
    sample_liquidation_snapshot,
    sample_open_interest,
    sample_trades,
)
from bmxbt.io.validate import (
    validate_book_depth,
    validate_funding_rate,
    validate_liquidation,
    validate_open_interest,
    validate_trades,
)
from bmxbt.logging_utils import get_logger
from bmxbt.utils import date_range, detect_ts_unit, hash_file


logger = get_logger(__name__)


_TS_COLS = ["timestamp", "time", "T", "ts", "transact_time"]
_PRICE_COLS = ["price", "p"]
_QTY_COLS = ["qty", "quantity", "q"]
_SIDE_COLS = ["isBuyerMaker", "is_buyer_maker"]

_FUNDING_TS_COLS = ["calc_time", "fundingTime", "funding_time", "timestamp", "time", "T", "ts"]
_FUNDING_RATE_COLS = ["last_funding_rate", "fundingRate", "funding_rate", "rate"]

_OI_TS_COLS = ["create_time", "createTime", "timestamp", "time", "T", "ts"]
_OI_COLS = ["sum_open_interest", "sumOpenInterest", "open_interest", "openInterest", "oi"]
_OI_VALUE_COLS = ["sum_open_interest_value", "sumOpenInterestValue", "open_interest_value"]

_LIQ_TS_COLS = ["time", "timestamp", "T", "ts"]
_LIQ_PRICE_COLS = ["average_price", "avgPrice", "ap", "price", "p"]
_LIQ_QTY_COLS = ["accumulated_fill_quantity", "original_quantity", "quantity", "qty", "q", "z"]

_KLINE_TS_COLS = ["open_time", "openTime", "t", "open_time_ms"]
_OPEN_COLS = ["open", "o"]
_HIGH_COLS = ["high", "h"]
_LOW_COLS = ["low", "l"]
_CLOSE_COLS = ["close", "c"]
_VOL_COLS = ["volume", "v", "vol"]

_LEVEL_RE = re.compile(r"^(bids|asks)\[(\d+)\]\.(price|qty|quantity)$")
_LEVEL_RE2 = re.compile(r"^(bid|ask)_(px|qty)_(\d+)$")
_INDEX_INTERVAL_RE = re.compile(
    r"^(?P<symbol>[^-]+)-(?P<interval>\d+[smhd])-(?P<day>\d{4}-\d{2}-\d{2})\.zip$"
)
_INDEX_INTERVALS = {"1m", "5m", "15m", "1h", "4h", "1d"}


def _read_zip_csv(zip_path: Path) -> pl.DataFrame:
    with zipfile.ZipFile(zip_path) as zf:
        names = [name for name in zf.namelist() if name.endswith(".csv")]
        if not names:
            raise ValueError(f"No CSV found in {zip_path}")
        with zf.open(names[0]) as handle:
            data = handle.read()
            return pl.read_csv(io.BytesIO(data), infer_schema_length=1000)


def _find_col(columns: list[str], candidates: list[str]) -> str:
    columns_set = set(columns)
    for name in candidates:
        if name in columns_set:
            return name
    lower_map = {col.lower(): col for col in columns}
    for name in candidates:
        key = name.lower()
        if key in lower_map:
            return lower_map[key]
    raise ValueError(f"Missing columns from candidates={candidates}")

def _find_optional_col(columns: list[str], candidates: list[str]) -> str | None:
    columns_set = set(columns)
    for name in candidates:
        if name in columns_set:
            return name
    lower_map = {col.lower(): col for col in columns}
    for name in candidates:
        key = name.lower()
        if key in lower_map:
            return lower_map[key]
    return None



def _normalize_ts_expr(ts_col: str, unit: str) -> pl.Expr:
    if unit == "ms":
        return pl.col(ts_col).cast(pl.Int64)
    if unit == "us":
        return (pl.col(ts_col) // 1000).cast(pl.Int64)
    if unit == "ns":
        return (pl.col(ts_col) // 1_000_000).cast(pl.Int64)
    raise ValueError(f"Invalid timestamp unit: {unit}")


def _normalize_ts_column(df: pl.DataFrame, ts_col: str, timestamp_unit: str) -> pl.Expr:
    max_ts = df.select(pl.col(ts_col).max()).item()
    if isinstance(max_ts, str):
        return (
            pl.col(ts_col)
            .str.to_datetime(strict=False)
            .dt.timestamp("ms")
            .cast(pl.Int64)
        )
    unit = timestamp_unit
    if unit == "auto":
        unit = detect_ts_unit(int(max_ts))
    return _normalize_ts_expr(ts_col, unit)


def _normalize_trades(df: pl.DataFrame, timestamp_unit: str) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _TS_COLS)
    price_col = _find_col(columns, _PRICE_COLS)
    qty_col = _find_col(columns, _QTY_COLS)
    side_expr = None
    for col in _SIDE_COLS:
        if col in columns:
            side_expr = pl.when(pl.col(col).cast(pl.Boolean)).then(-1).otherwise(1)
            break
    if side_expr is None and "side" in columns:
        side_expr = (
            pl.when(pl.col("side").cast(pl.Utf8).str.to_lowercase().is_in(["buy", "b"]))
            .then(1)
            .otherwise(-1)
        )
    if side_expr is None:
        raise ValueError("Missing side column for trades/aggTrades")
    df = df.select(
        [
            _normalize_ts_column(df, ts_col, timestamp_unit).alias("ts"),
            pl.col(price_col).cast(pl.Float64).alias("price"),
            pl.col(qty_col).cast(pl.Float64).alias("qty"),
            side_expr.cast(pl.Int8).alias("side"),
        ]
    )
    return df.sort("ts")


def _map_depth_columns(columns: list[str]) -> dict[tuple[str, str, int], str]:
    mapping: dict[tuple[str, str, int], str] = {}
    for col in columns:
        match = _LEVEL_RE.match(col)
        if match:
            side = "bid" if match.group(1) == "bids" else "ask"
            level = int(match.group(2)) + 1
            field = "px" if match.group(3) == "price" else "qty"
            mapping[(side, field, level)] = col
            continue
        match = _LEVEL_RE2.match(col)
        if match:
            side = match.group(1)
            field = match.group(2)
            level = int(match.group(3))
            mapping[(side, field, level)] = col
    return mapping

def _normalize_index_price_klines(
    df: pl.DataFrame, timestamp_unit: str, interval: str | None
) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _KLINE_TS_COLS)
    open_col = _find_col(columns, _OPEN_COLS)
    high_col = _find_col(columns, _HIGH_COLS)
    low_col = _find_col(columns, _LOW_COLS)
    close_col = _find_col(columns, _CLOSE_COLS)
    vol_col = _find_optional_col(columns, _VOL_COLS)
    exprs = [
        _normalize_ts_column(df, ts_col, timestamp_unit).alias("ts"),
        pl.col(open_col).cast(pl.Float64).alias("open"),
        pl.col(high_col).cast(pl.Float64).alias("high"),
        pl.col(low_col).cast(pl.Float64).alias("low"),
        pl.col(close_col).cast(pl.Float64).alias("close"),
    ]
    if interval:
        exprs.append(pl.lit(interval, dtype=pl.Utf8).alias("interval"))
    if vol_col:
        exprs.append(pl.col(vol_col).cast(pl.Float64).alias("volume"))
    else:
        exprs.append(pl.lit(0.0, dtype=pl.Float64).alias("volume"))
    return df.select(exprs).sort("ts")


def _normalize_funding_rate(df: pl.DataFrame, timestamp_unit: str) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _FUNDING_TS_COLS)
    rate_col = _find_col(columns, _FUNDING_RATE_COLS)
    return df.select(
        [
            _normalize_ts_column(df, ts_col, timestamp_unit).alias("ts"),
            pl.col(rate_col).cast(pl.Float64).alias("rate"),
        ]
    ).sort("ts")


def _normalize_open_interest(df: pl.DataFrame, timestamp_unit: str) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _OI_TS_COLS)
    oi_col = _find_col(columns, _OI_COLS)
    value_col = _find_optional_col(columns, _OI_VALUE_COLS)
    exprs = [
        _normalize_ts_column(df, ts_col, timestamp_unit).alias("ts"),
        pl.col(oi_col).cast(pl.Float64).alias("open_interest"),
    ]
    if value_col:
        exprs.append(pl.col(value_col).cast(pl.Float64).alias("open_interest_value"))
    else:
        exprs.append(pl.lit(None, dtype=pl.Float64).alias("open_interest_value"))
    return df.select(exprs).sort("ts")


def _normalize_liquidation(df: pl.DataFrame, timestamp_unit: str) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _LIQ_TS_COLS)
    price_col = _find_col(columns, _LIQ_PRICE_COLS)
    qty_col = _find_col(columns, _LIQ_QTY_COLS)
    if "side" not in columns:
        raise ValueError("Missing side column for liquidationSnapshot")
    side_expr = (
        pl.when(pl.col("side").cast(pl.Utf8).str.to_uppercase().is_in(["BUY", "B"]))
        .then(1)
        .otherwise(-1)
    )
    return df.select(
        [
            _normalize_ts_column(df, ts_col, timestamp_unit).alias("ts"),
            side_expr.cast(pl.Int8).alias("side"),
            pl.col(price_col).cast(pl.Float64).alias("price"),
            pl.col(qty_col).cast(pl.Float64).alias("qty"),
        ]
    ).sort("ts")


def _parse_index_interval(zip_path: Path) -> str | None:
    match = _INDEX_INTERVAL_RE.match(zip_path.name)
    if not match:
        return None
    interval = match.group("interval")
    if interval not in _INDEX_INTERVALS:
        return None
    return interval


def _normalize_book_depth(
    df: pl.DataFrame, depth_levels: int, timestamp_unit: str
) -> pl.DataFrame:
    columns = df.columns
    ts_col = _find_col(columns, _TS_COLS)
    mapping = _map_depth_columns(columns)
    exprs = [_normalize_ts_column(df, ts_col, timestamp_unit).alias("ts")]
    for level in range(1, depth_levels + 1):
        for side in ("bid", "ask"):
            for field in ("px", "qty"):
                col_name = f"{side}_{field}_{level}"
                source = mapping.get((side, field, level))
                if source:
                    exprs.append(pl.col(source).cast(pl.Float64).alias(col_name))
                else:
                    exprs.append(pl.lit(None, dtype=pl.Float64).alias(col_name))
    df = df.select(exprs)
    return df.sort("ts")


def ingest_zip(
    settings: Settings,
    dataset: str,
    symbol: str,
    zip_path: Path,
    day: date,
    overwrite: bool = False,
) -> None:
    out_dir = lake_partition_path(settings.lake_root, dataset, symbol, day)
    if out_dir.exists() and list(out_dir.glob("*.parquet")):
        if overwrite:
            for part in out_dir.glob("*.parquet"):
                part.unlink()
        else:
            logger.info(
                "ingest_skip dataset=%s symbol=%s date=%s",
                dataset,
                symbol,
                day.isoformat(),
            )
            return
    if out_dir.exists() and list(out_dir.glob("*.parquet")):
        logger.info(
            "ingest_skip dataset=%s symbol=%s date=%s", dataset, symbol, day.isoformat()
        )
        return
    df = _read_zip_csv(zip_path)
    validation = None
    if dataset in {"trades", "aggTrades"}:
        norm = _normalize_trades(df, settings.timestamp_unit)
        validation = validate_trades(norm)
    elif dataset == "bookDepth":
        norm = _normalize_book_depth(df, settings.depth_levels, settings.timestamp_unit)
        validation = validate_book_depth(norm)
    elif dataset == "fundingRate":
        norm = _normalize_funding_rate(df, settings.timestamp_unit)
        validation = validate_funding_rate(norm)
    elif dataset == "openInterest":
        norm = _normalize_open_interest(df, settings.timestamp_unit)
        validation = validate_open_interest(norm)
    elif dataset == "liquidationSnapshot":
        norm = _normalize_liquidation(df, settings.timestamp_unit)
        validation = validate_liquidation(norm)
    elif dataset in {"indexPriceKlines", "klines"}:
        interval = _parse_index_interval(zip_path)
        norm = _normalize_index_price_klines(df, settings.timestamp_unit, interval)
    else:
        raise ValueError(f"Unsupported dataset: {dataset}")
    if validation is not None:
        norm = validation.clean
    out_dir.mkdir(parents=True, exist_ok=True)
    part_path = out_dir / "part-0000.parquet"
    norm.write_parquet(part_path)
    if validation is not None:
        (out_dir / "validation.json").write_text(
            json.dumps(validation.report), encoding="utf-8"
        )
        if validation.quarantine.height > 0:
            validation.quarantine.write_parquet(out_dir / "quarantine.parquet")
        if validation.quarantine.height > 0 or not validation.report["monotonic"]:
            logger.warning(
                "ingest_validation dataset=%s symbol=%s date=%s invalid=%s duplicates=%s",
                dataset,
                symbol,
                day.isoformat(),
                validation.report["invalid_removed"],
                validation.report["duplicates_removed"],
            )
    rows = norm.height
    min_ts = int(norm.get_column("ts").min())
    max_ts = int(norm.get_column("ts").max())
    file_hash = hash_file(zip_path)
    is_complete = rows > 0
    write_coverage(
        settings.lake_root,
        dataset=dataset,
        symbol=symbol,
        day=day,
        rows=rows,
        min_ts=min_ts,
        max_ts=max_ts,
        file_hash=file_hash,
        is_complete=is_complete,
    )
    logger.info(
        "ingest_done dataset=%s symbol=%s date=%s rows=%s",
        dataset,
        symbol,
        day.isoformat(),
        rows,
    )


def ingest_dataset(
    settings: Settings,
    dataset: str,
    symbol: str,
    year: int,
    sample: bool = False,
    overwrite: bool = False,
) -> None:
    if sample:
        _ingest_sample(settings, dataset, symbol, year, overwrite=overwrite)
        return
    raw_files = discover_raw_files(
        settings.raw_root, dataset=dataset, symbol=symbol, year=year
    )
    if not raw_files:
        raise FileNotFoundError(
            "No ZIPs found. Set BMXBT_RAW_ROOT or update shared/config/config.yaml (or BMXBT_CONFIG) to your "
            f"data root. raw_root={settings.raw_root} dataset={dataset} "
            f"symbol={symbol} year={year}"
        )
    for (ds, sym, day), path in sorted(raw_files.items(), key=lambda item: item[0][2]):
        ingest_zip(settings, ds, sym, path, day, overwrite=overwrite)


def _ingest_sample(
    settings: Settings, dataset: str, symbol: str, year: int, overwrite: bool = False
) -> None:
    start_day = date(year, 1, 1)
    end_day = date(year, 12, 31)
    for day in date_range(start_day, end_day):
        out_dir = lake_partition_path(settings.lake_root, dataset, symbol, day)
        if out_dir.exists() and list(out_dir.glob("*.parquet")):
            if overwrite:
                for part in out_dir.glob("*.parquet"):
                    part.unlink()
            else:
                continue
        if dataset in {"trades", "aggTrades"}:
            df = sample_trades(day)
        elif dataset == "bookDepth":
            df = sample_book_depth(day, settings.depth_levels)
        elif dataset == "fundingRate":
            df = sample_funding_rate(day)
        elif dataset == "openInterest":
            df = sample_open_interest(day)
        elif dataset == "liquidationSnapshot":
            df = sample_liquidation_snapshot(day)
        elif dataset == "indexPriceKlines":
            df = sample_index_price_klines(day)
        else:
            raise ValueError(f"Unsupported dataset: {dataset}")
        out_dir.mkdir(parents=True, exist_ok=True)
        part_path = out_dir / "part-0000.parquet"
        df.write_parquet(part_path)
        rows = df.height
        min_ts = int(df.get_column("ts").min())
        max_ts = int(df.get_column("ts").max())
        write_coverage(
            settings.lake_root,
            dataset=dataset,
            symbol=symbol,
            day=day,
            rows=rows,
            min_ts=min_ts,
            max_ts=max_ts,
            file_hash="sample",
            is_complete=True,
        )

