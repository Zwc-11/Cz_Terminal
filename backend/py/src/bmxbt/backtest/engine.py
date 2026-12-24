from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional

import polars as pl

from bmxbt.execution.model import fill_market_order
from bmxbt.research.future_blind import assert_orders_blind


@dataclass(frozen=True)
class Order:
    ts: int
    side: int
    qty: float


@dataclass(frozen=True)
class TradeFill:
    ts: int
    side: int
    qty: float
    price: float
    fee: float
    levels_used: int


@dataclass(frozen=True)
class BacktestResult:
    equity: pl.DataFrame
    trades: pl.DataFrame
    summary: dict


def _forward_fill_index(ts_array, ts: int) -> Optional[int]:
    """First book snapshot at or after ``ts`` (no stale fills)."""
    import numpy as np

    idx = int(np.searchsorted(ts_array, ts, side="left"))
    if idx >= len(ts_array):
        return None
    return idx


def _extract_levels(row: dict, depth_levels: int) -> tuple[list[float], list[float], list[float], list[float]]:
    bid_px = []
    bid_qty = []
    ask_px = []
    ask_qty = []
    for level in range(1, depth_levels + 1):
        bid_px.append(row.get(f"bid_px_{level}"))
        bid_qty.append(row.get(f"bid_qty_{level}"))
        ask_px.append(row.get(f"ask_px_{level}"))
        ask_qty.append(row.get(f"ask_qty_{level}"))
    return bid_px, bid_qty, ask_px, ask_qty


def execute_orders(
    orders: Iterable[Order],
    book_df: pl.DataFrame,
    depth_levels: int,
    fees_bps: float,
    use_rust: bool = True,
    latency_ms: int = 0,
) -> List[TradeFill]:
    if book_df.is_empty():
        raise ValueError("bookDepth data is required for execution")
    book_df = book_df.sort("ts")
    ts_array = book_df.get_column("ts").to_numpy()
    rows = book_df.to_dicts()
    fills: List[TradeFill] = []
    for order in orders:
        arrival_ts = order.ts + max(latency_ms, 0)
        idx = _forward_fill_index(ts_array, arrival_ts)
        if idx is None:
            continue
        fill_ts = int(ts_array[idx])
        bid_px, bid_qty, ask_px, ask_qty = _extract_levels(rows[idx], depth_levels)
        fill_px, filled_qty, levels_used = fill_market_order(
            bid_px, bid_qty, ask_px, ask_qty, order.side, order.qty, use_rust=use_rust
        )
        if filled_qty <= 0:
            continue
        fee = fill_px * filled_qty * fees_bps / 10_000.0
        fills.append(
            TradeFill(
                ts=fill_ts,
                side=order.side,
                qty=filled_qty,
                price=fill_px,
                fee=fee,
                levels_used=levels_used,
            )
        )
    return fills


def bar_interval(bars: pl.DataFrame) -> int:
    """Length of a bar in the unit of ``bar_ts``; 1 when there is only one bar."""
    gaps = bars.sort("bar_ts").get_column("bar_ts").diff().drop_nulls()
    return max(int(gaps.min()), 1) if len(gaps) else 1


def _equity_curve(bars: pl.DataFrame, fills: List[TradeFill]) -> pl.DataFrame:
    """Value at the close of each bar, with every fill up to that close."""
    bars = bars.sort("bar_ts")
    length = bar_interval(bars)
    fills_sorted = sorted(fills, key=lambda f: f.ts)
    position = 0.0
    cash = 0.0
    equity_rows = []
    fill_idx = 0
    for row in bars.iter_rows(named=True):
        ts = int(row["bar_ts"])
        while fill_idx < len(fills_sorted) and fills_sorted[fill_idx].ts < ts + length:
            fill = fills_sorted[fill_idx]
            position += fill.side * fill.qty
            cash -= fill.side * fill.qty * fill.price
            cash -= fill.fee
            fill_idx += 1
        equity = cash + position * float(row["close"])
        equity_rows.append((ts, equity))
    df = pl.DataFrame(equity_rows, schema=["ts", "equity"])
    running_max = df.get_column("equity").cum_max()
    drawdown = (df.get_column("equity") - running_max) / running_max
    return df.with_columns(drawdown.alias("drawdown"))


def buy_and_hold_orders(bars: pl.DataFrame, qty: float) -> List[Order]:
    if bars.is_empty():
        return []
    bars = bars.sort("bar_ts")
    first_ts = int(bars.get_column("bar_ts")[0])
    last_ts = int(bars.get_column("bar_ts")[-1])
    return [Order(ts=first_ts, side=1, qty=qty), Order(ts=last_ts, side=-1, qty=qty)]


def _event_equity_curve(events: pl.DataFrame, fills: List[TradeFill]) -> pl.DataFrame:
    events = events.sort("ts")
    fills_sorted = sorted(fills, key=lambda f: f.ts)
    position = 0.0
    cash = 0.0
    equity_rows = []
    fill_idx = 0
    for row in events.iter_rows(named=True):
        ts = int(row["ts"])
        while fill_idx < len(fills_sorted) and fills_sorted[fill_idx].ts <= ts:
            fill = fills_sorted[fill_idx]
            position += fill.side * fill.qty
            cash -= fill.side * fill.qty * fill.price
            cash -= fill.fee
            fill_idx += 1
        equity = cash + position * float(row["price"])
        equity_rows.append((ts, equity))
    df = pl.DataFrame(equity_rows, schema=["ts", "equity"])
    running_max = df.get_column("equity").cum_max()
    drawdown = (df.get_column("equity") - running_max) / running_max
    return df.with_columns(drawdown.alias("drawdown"))


def run_bar_backtest(
    bars: pl.DataFrame,
    book_df: pl.DataFrame,
    depth_levels: int,
    fees_bps: float,
    qty: float,
    strategy_fn: Optional[Callable[[pl.DataFrame, float], List[Order]]] = None,
    use_rust: bool = True,
) -> BacktestResult:
    """Orders of a strategy on closed bars, filled at the first book at or after each order.

    ``bar_ts`` is when a bar opens, so an order based on its close must carry a later ``ts``: the
    close, ``bar_ts`` plus one interval. A strategy that dates it earlier, or uses the future in
    any other way, is refused (``research.future_blind``).
    """
    if strategy_fn is None:
        orders = buy_and_hold_orders(bars, qty)
    else:
        orders = strategy_fn(bars, qty)
        assert_orders_blind(lambda known: strategy_fn(known, qty), bars, bar_interval(bars))
    fills = execute_orders(orders, book_df, depth_levels, fees_bps, use_rust=use_rust)
    equity = _equity_curve(bars, fills)
    trades = pl.DataFrame([fill.__dict__ for fill in fills]) if fills else pl.DataFrame()
    summary = {
        "num_trades": len(fills),
        "total_fees": float(sum(f.fee for f in fills)),
        "final_equity": float(equity.get_column("equity")[-1])
        if not equity.is_empty()
        else 0.0,
    }
    return BacktestResult(equity=equity, trades=trades, summary=summary)


def run_event_backtest(
    events: pl.DataFrame,
    book_df: pl.DataFrame,
    depth_levels: int,
    fees_bps: float,
    qty: float,
    strategy_fn: Callable[[pl.DataFrame, float], List[Order]],
    use_rust: bool = True,
    latency_ms: int = 1,
) -> BacktestResult:
    """Like `run_bar_backtest`, for single trades. A trade is known at its own ``ts``; an order that
    answers it reaches the market ``latency_ms`` later."""
    events = events.sort("ts")
    orders = strategy_fn(events, qty)
    assert_orders_blind(lambda known: strategy_fn(known, qty), events, 0, "ts")
    fills = execute_orders(
        orders, book_df, depth_levels, fees_bps, use_rust=use_rust, latency_ms=latency_ms
    )
    equity = _event_equity_curve(events, fills)
    trades = pl.DataFrame([fill.__dict__ for fill in fills]) if fills else pl.DataFrame()
    summary = {
        "num_trades": len(fills),
        "total_fees": float(sum(f.fee for f in fills)),
        "final_equity": float(equity.get_column("equity")[-1])
        if not equity.is_empty()
        else 0.0,
    }
    return BacktestResult(equity=equity, trades=trades, summary=summary)
