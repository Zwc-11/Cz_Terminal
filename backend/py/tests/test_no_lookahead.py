"""No-lookahead / stale-book fill guards for the vectorized bar backtest.

See AUDIT.md Phase 4 item 1 and Phase 19 action 2: an order must fill against the
first book snapshot at or after its arrival time, never an earlier (stale) one.
"""

from __future__ import annotations

import polars as pl

from bmxbt.backtest.engine import Order, execute_orders


def _book_with_jump() -> pl.DataFrame:
    # Book jumps 100% between the two snapshots (ask 100 -> 200).
    return pl.DataFrame(
        {
            "ts": [0, 1000],
            "bid_px_1": [99.0, 199.0],
            "bid_qty_1": [10.0, 10.0],
            "ask_px_1": [100.0, 200.0],
            "ask_qty_1": [10.0, 10.0],
        }
    )


def test_order_fills_at_post_arrival_snapshot_not_stale():
    """A buy landing mid-gap fills at the POST-move snapshot (200), never 100."""
    book = _book_with_jump()
    # Order arrives at ts=500, between the two snapshots.
    fills = execute_orders(
        [Order(ts=500, side=1, qty=1.0)],
        book,
        depth_levels=1,
        fees_bps=0.0,
        use_rust=False,
    )
    assert len(fills) == 1
    # Old buggy behaviour filled at the ts=0 book (ask 100). Correct fill is ts=1000.
    assert fills[0].price == 200.0, "must fill at the post-arrival book, not the stale one"
    assert fills[0].ts == 1000


def test_order_exactly_on_snapshot_fills_there():
    book = _book_with_jump()
    fills = execute_orders(
        [Order(ts=0, side=1, qty=1.0)],
        book,
        depth_levels=1,
        fees_bps=0.0,
        use_rust=False,
    )
    assert len(fills) == 1
    assert fills[0].price == 100.0
    assert fills[0].ts == 0


def test_order_past_last_snapshot_is_dropped():
    """An order arriving after the last snapshot is unfillable (no stale fill)."""
    book = _book_with_jump()  # last snapshot at ts=1000
    fills = execute_orders(
        [Order(ts=5000, side=1, qty=1.0)],
        book,
        depth_levels=1,
        fees_bps=0.0,
        use_rust=False,
    )
    assert fills == []


def test_latency_pushes_fill_to_next_snapshot():
    """With latency, an order at ts=0 that would fill at ts=0 instead waits."""
    book = _book_with_jump()
    fills = execute_orders(
        [Order(ts=0, side=1, qty=1.0)],
        book,
        depth_levels=1,
        fees_bps=0.0,
        use_rust=False,
        latency_ms=500,  # arrival 500 -> first snapshot >= 500 is ts=1000
    )
    assert len(fills) == 1
    assert fills[0].price == 200.0
    assert fills[0].ts == 1000
