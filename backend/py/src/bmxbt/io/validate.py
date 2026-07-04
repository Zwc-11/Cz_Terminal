"""Silver-layer data validation (AUDIT.md Phase 11 / Phase 4 #16, #19).

Normalized frames are passed through a validator before landing in the lake:
duplicate rows (Binance zips repeat boundary rows), non-positive price/qty, and
invalid trade sides are quarantined rather than silently trusted. Each result
carries a report so ingest can surface data-quality issues instead of hiding them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict

import polars as pl

_TRADE_DEDUP_KEYS = ["ts", "price", "qty", "side"]


@dataclass
class ValidationResult:
    clean: pl.DataFrame
    quarantine: pl.DataFrame
    report: Dict[str, object] = field(default_factory=dict)


def _ts_monotonic(df: pl.DataFrame) -> bool:
    if df.height <= 1 or "ts" not in df.columns:
        return True
    diffs = df.get_column("ts").diff().drop_nulls()
    if diffs.is_empty():
        return True
    return bool(diffs.min() >= 0)


def _validate_priced_rows(df: pl.DataFrame, label: str) -> ValidationResult:
    """Shared validation for ts/side/price/qty event rows (trades, liquidations):
    quarantine non-positive price/qty or invalid side, dedup, and ts-sort."""
    input_rows = df.height
    valid = (pl.col("price") > 0) & (pl.col("qty") > 0) & pl.col("side").is_in([-1, 1])
    clean = df.filter(valid)
    quarantine = df.filter(~valid)
    invalid_removed = quarantine.height

    before = clean.height
    clean = clean.unique(subset=_TRADE_DEDUP_KEYS, keep="first", maintain_order=True).sort("ts")
    duplicates_removed = before - clean.height

    report: Dict[str, object] = {
        "dataset": label,
        "input_rows": input_rows,
        "output_rows": clean.height,
        "invalid_removed": invalid_removed,
        "duplicates_removed": duplicates_removed,
        "monotonic": _ts_monotonic(clean),
    }
    return ValidationResult(clean=clean, quarantine=quarantine, report=report)


def validate_trades(df: pl.DataFrame) -> ValidationResult:
    """Quarantine rows with non-positive price/qty or an invalid side, then drop
    duplicate prints and return a ts-sorted clean frame."""
    return _validate_priced_rows(df, "trades")


def validate_liquidation(df: pl.DataFrame) -> ValidationResult:
    """Validate exchange liquidation prints (same shape as trades)."""
    return _validate_priced_rows(df, "liquidationSnapshot")


def validate_book_depth(df: pl.DataFrame) -> ValidationResult:
    """Quarantine snapshots with no usable side (no positive best bid or ask),
    drop exact duplicate rows, and return a ts-sorted clean frame."""
    input_rows = df.height
    columns = df.columns
    conditions = []
    if "bid_px_1" in columns:
        conditions.append(pl.col("bid_px_1").fill_null(0.0) > 0)
    if "ask_px_1" in columns:
        conditions.append(pl.col("ask_px_1").fill_null(0.0) > 0)

    if conditions:
        valid = conditions[0]
        for condition in conditions[1:]:
            valid = valid | condition
        clean = df.filter(valid)
        quarantine = df.filter(~valid)
    else:
        clean = df
        quarantine = df.head(0)
    invalid_removed = quarantine.height

    before = clean.height
    clean = clean.unique(keep="first", maintain_order=True).sort("ts")
    duplicates_removed = before - clean.height

    report: Dict[str, object] = {
        "dataset": "bookDepth",
        "input_rows": input_rows,
        "output_rows": clean.height,
        "invalid_removed": invalid_removed,
        "duplicates_removed": duplicates_removed,
        "monotonic": _ts_monotonic(clean),
    }
    return ValidationResult(clean=clean, quarantine=quarantine, report=report)


def validate_funding_rate(df: pl.DataFrame) -> ValidationResult:
    """Dedup funding settlements to one row per timestamp and return them ts-sorted.
    Funding rates are legitimately negative, so there is no positivity check."""
    input_rows = df.height
    clean = df.unique(subset=["ts"], keep="first", maintain_order=True).sort("ts")
    report: Dict[str, object] = {
        "dataset": "fundingRate",
        "input_rows": input_rows,
        "output_rows": clean.height,
        "invalid_removed": 0,
        "duplicates_removed": input_rows - clean.height,
        "monotonic": _ts_monotonic(clean),
    }
    return ValidationResult(clean=clean, quarantine=df.head(0), report=report)


def validate_open_interest(df: pl.DataFrame) -> ValidationResult:
    """Quarantine rows with missing or negative open interest, dedup per ts, sort."""
    input_rows = df.height
    valid = pl.col("open_interest").fill_null(-1.0) >= 0
    clean = df.filter(valid)
    quarantine = df.filter(~valid)
    invalid_removed = quarantine.height

    before = clean.height
    clean = clean.unique(subset=["ts"], keep="first", maintain_order=True).sort("ts")
    duplicates_removed = before - clean.height

    report: Dict[str, object] = {
        "dataset": "openInterest",
        "input_rows": input_rows,
        "output_rows": clean.height,
        "invalid_removed": invalid_removed,
        "duplicates_removed": duplicates_removed,
        "monotonic": _ts_monotonic(clean),
    }
    return ValidationResult(clean=clean, quarantine=quarantine, report=report)
