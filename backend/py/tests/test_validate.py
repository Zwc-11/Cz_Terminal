"""Tests for silver-layer data validators (AUDIT.md Phase 11 / Phase 4 #16, #19)."""

from __future__ import annotations

import polars as pl

from bmxbt.io.validate import validate_book_depth, validate_trades


def test_trades_dedup_removes_duplicate_prints() -> None:
    df = pl.DataFrame(
        {"ts": [1, 1, 2], "price": [100.0, 100.0, 101.0], "qty": [1.0, 1.0, 2.0], "side": [1, 1, -1]}
    )
    result = validate_trades(df)
    assert result.report["duplicates_removed"] == 1
    assert result.clean.height == 2


def test_trades_quarantine_invalid_price_qty_side() -> None:
    df = pl.DataFrame(
        {
            "ts": [1, 2, 3, 4],
            "price": [100.0, 0.0, 101.0, 102.0],  # row 2: price 0
            "qty": [1.0, 1.0, -1.0, 1.0],  # row 3: qty < 0
            "side": [1, 1, -1, 0],  # row 4: side 0
        }
    )
    result = validate_trades(df)
    assert result.report["invalid_removed"] == 3
    assert result.clean.height == 1
    assert result.clean.get_column("ts").to_list() == [1]
    assert result.quarantine.height == 3


def test_trades_clean_is_sorted_and_monotonic() -> None:
    df = pl.DataFrame(
        {"ts": [3, 1, 2], "price": [100.0, 101.0, 102.0], "qty": [1.0, 1.0, 1.0], "side": [1, -1, 1]}
    )
    result = validate_trades(df)
    assert result.clean.get_column("ts").to_list() == [1, 2, 3]
    assert result.report["monotonic"] is True
    assert result.report["input_rows"] == 3
    assert result.report["output_rows"] == 3


def test_book_depth_dedup_and_quarantine_empty_snapshot() -> None:
    df = pl.DataFrame(
        {
            "ts": [1, 1, 2, 3],
            "bid_px_1": [99.0, 99.0, 0.0, 100.0],  # ts=2 has no usable side
            "bid_qty_1": [1.0, 1.0, 0.0, 1.0],
            "ask_px_1": [101.0, 101.0, 0.0, 102.0],
            "ask_qty_1": [1.0, 1.0, 0.0, 1.0],
        }
    )
    result = validate_book_depth(df)
    assert result.report["invalid_removed"] == 1  # the empty snapshot
    assert result.report["duplicates_removed"] == 1  # the exact-duplicate row
    assert result.clean.height == 2
    assert result.clean.get_column("ts").to_list() == [1, 3]


def test_clean_data_passes_through_unchanged() -> None:
    df = pl.DataFrame(
        {"ts": [1, 2, 3], "price": [100.0, 101.0, 102.0], "qty": [1.0, 1.0, 1.0], "side": [1, -1, 1]}
    )
    result = validate_trades(df)
    assert result.report["invalid_removed"] == 0
    assert result.report["duplicates_removed"] == 0
    assert result.clean.height == 3
    assert result.quarantine.height == 0
