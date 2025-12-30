from __future__ import annotations

from typing import Iterable, List, Tuple

import polars as pl

from bmxbt.backtest.engine import Order, TradeFill, execute_orders as _execute_orders
from bmxbt.execution.model import fill_market_order


def apply_fees_bps(price: float, qty: float, fees_bps: float) -> float:
    return price * qty * fees_bps / 10_000.0


def apply_slippage_bps(price: float, side: int, slippage_bps: float) -> float:
    if slippage_bps <= 0:
        return price
    slip = slippage_bps / 10_000.0
    return price * (1 + slip if side > 0 else 1 - slip)


def simulate_depth_fill(
    bid_px: List[float],
    bid_qty: List[float],
    ask_px: List[float],
    ask_qty: List[float],
    side: int,
    qty: float,
    use_rust: bool = True,
) -> Tuple[float, float, int]:
    return fill_market_order(
        bid_px, bid_qty, ask_px, ask_qty, side, qty, use_rust=use_rust
    )


def execute_orders(
    orders: Iterable[Order],
    book_df: pl.DataFrame,
    depth_levels: int,
    fees_bps: float,
    use_rust: bool = True,
) -> List[TradeFill]:
    return _execute_orders(
        orders=orders,
        book_df=book_df,
        depth_levels=depth_levels,
        fees_bps=fees_bps,
        use_rust=use_rust,
    )
