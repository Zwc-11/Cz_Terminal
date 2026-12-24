from __future__ import annotations

from typing import Dict, List, Optional

import polars as pl

from bmxbt.backtest.engine import Order, TradeFill, bar_interval


def fill_price_at(bars: pl.DataFrame, ts: int, tf_ms: int) -> float:
    """The first price an order dated ``ts`` could really get; 0.0 when there is none.

    At a bar's open that is its open, at the bar's last millisecond its close. An order in between
    waits for the next open: the bar's close is still ahead of it, and its open has passed. Until
    December 2026 every order got the close of the bar it was dated in, so "next open" was filled
    one whole bar later in price than in time.
    """
    if bars.is_empty():
        return 0.0
    bars = bars.sort("bar_ts")
    ts_array = bars.get_column("bar_ts").to_numpy()
    idx = int((ts_array < ts).sum())  # first bar that opens at or after ts
    if idx > 0 and ts == int(ts_array[idx - 1]) + tf_ms - 1:
        return float(bars.get_column("close")[idx - 1])
    if idx >= len(ts_array):
        return 0.0
    return float(bars.get_column("open")[idx])


def build_orders(bars: pl.DataFrame, qty: float, tf_ms: int, timing: str) -> List[Order]:
    if bars.is_empty():
        return []
    bars = bars.sort("bar_ts")
    ts = bars.get_column("bar_ts").to_list()
    if len(ts) == 1:
        entry_ts = int(ts[0])
        exit_ts = int(ts[0])
    elif timing == "next_open":
        entry_ts = int(ts[1])
        exit_ts = int(ts[-1])
    else:
        entry_ts = int(ts[0] + tf_ms - 1)
        exit_ts = int(ts[-1] + tf_ms - 1)
    return [Order(ts=entry_ts, side=1, qty=qty), Order(ts=exit_ts, side=-1, qty=qty)]


def fills_from_price(
    orders: List[Order],
    bars: pl.DataFrame,
    fees_bps: float,
    slippage_model: str,
    slippage_bps: float,
    tf_ms: int,
) -> List[TradeFill]:
    fills: List[TradeFill] = []
    for order in orders:
        px = fill_price_at(bars, order.ts, tf_ms)
        if px <= 0:
            continue
        if slippage_model == "bps" and slippage_bps > 0:
            slip = slippage_bps / 10_000.0
            px = px * (1 + slip if order.side > 0 else 1 - slip)
        fee = px * order.qty * fees_bps / 10_000.0
        fills.append(
            TradeFill(
                ts=order.ts,
                side=order.side,
                qty=order.qty,
                price=px,
                fee=fee,
                levels_used=0,
            )
        )
    return fills


def equity_and_positions(
    bars: pl.DataFrame,
    fills: List[TradeFill],
) -> tuple[pl.DataFrame, pl.DataFrame]:
    bars = bars.sort("bar_ts")
    length = bar_interval(bars)
    fills_sorted = sorted(fills, key=lambda fill: fill.ts)
    position = 0.0
    avg_price = 0.0
    cash = 0.0
    equity_rows = []
    position_rows = []
    fill_idx = 0
    for row in bars.iter_rows(named=True):
        ts = int(row["bar_ts"])
        while fill_idx < len(fills_sorted) and fills_sorted[fill_idx].ts < ts + length:
            fill = fills_sorted[fill_idx]
            new_position = position + fill.side * fill.qty
            if position == 0 or (position > 0 and fill.side > 0) or (position < 0 and fill.side < 0):
                total_qty = abs(position) + fill.qty
                avg_price = ((abs(position) * avg_price) + (fill.qty * fill.price)) / max(total_qty, 1e-9)
            elif new_position == 0:
                avg_price = 0.0
            position = new_position
            cash -= fill.side * fill.qty * fill.price
            cash -= fill.fee
            fill_idx += 1
        equity = cash + position * float(row["close"])
        equity_rows.append((ts, equity))
        unrealized = (float(row["close"]) - avg_price) * position if position != 0 else 0.0
        position_rows.append((ts, position, avg_price, unrealized))
    equity_df = pl.DataFrame(equity_rows, schema=["ts", "equity"])
    peak = pl.col("equity").cum_max()
    # Guard against a non-positive running peak (equity starts at 0 before the
    # first fill): (equity - peak) / peak would be 0/0 = NaN. A non-positive peak
    # means no gain has been recorded yet, so drawdown is 0. (AUDIT Phase 4 #24.)
    equity_df = equity_df.with_columns(
        pl.when(peak > 0)
        .then((pl.col("equity") - peak) / peak)
        .otherwise(0.0)
        .alias("drawdown")
    )
    positions_df = pl.DataFrame(
        position_rows,
        schema=["ts", "position_qty", "avg_price", "unrealized_pnl"],
    )
    return equity_df, positions_df


def trades_from_fills(fills: List[TradeFill]) -> List[Dict[str, object]]:
    trades = []
    open_fill: Optional[TradeFill] = None
    for fill in sorted(fills, key=lambda item: item.ts):
        if open_fill is None:
            open_fill = fill
            continue
        entry = open_fill
        exit_fill = fill
        side = "long" if entry.side > 0 else "short"
        direction = 1 if side == "long" else -1
        pnl = (exit_fill.price - entry.price) * entry.qty * direction
        pnl -= entry.fee + exit_fill.fee
        trades.append(
            {
                "ts_entry": entry.ts,
                "ts_exit": exit_fill.ts,
                "side": side,
                "qty": entry.qty,
                "entry_price": entry.price,
                "exit_price": exit_fill.price,
                "pnl": pnl,
                "reason": "strategy",
            }
        )
        open_fill = None
    return trades


def df_rows(df: pl.DataFrame) -> List[Dict[str, object]]:
    rows = []
    for row in df.iter_rows(named=True):
        out: Dict[str, object] = {}
        for key, value in row.items():
            if isinstance(value, bool):
                out[key] = bool(value)
            elif isinstance(value, int):
                out[key] = int(value)
            elif isinstance(value, float):
                out[key] = float(value)
            elif hasattr(value, "item"):
                out[key] = value.item()
            else:
                out[key] = value
        rows.append(out)
    return rows


def rows_from_data(data: object) -> List[Dict[str, object]]:
    if isinstance(data, pl.DataFrame):
        return df_rows(data)
    if isinstance(data, list):
        return data
    return []


def build_blotter_from_fills(
    fills: List[TradeFill],
    trades: List[Dict[str, object]],
) -> List[Dict[str, object]]:
    pnl_by_exit: Dict[int, List[float]] = {}
    for trade in trades:
        exit_ts = int(trade.get("ts_exit", 0))
        pnl_by_exit.setdefault(exit_ts, []).append(float(trade.get("pnl", 0.0)))
    position = 0.0
    rows: List[Dict[str, object]] = []
    for fill in sorted(fills, key=lambda item: item.ts):
        position += fill.side * fill.qty
        pnl = None
        if fill.ts in pnl_by_exit and pnl_by_exit[fill.ts]:
            pnl = pnl_by_exit[fill.ts].pop(0)
        rows.append(
            {
                "ts": int(fill.ts),
                "side": "BUY" if fill.side > 0 else "SELL",
                "qty": float(fill.qty),
                "price": float(fill.price),
                "fee": float(fill.fee),
                "pnl": pnl,
                "position": float(position),
                "levels_used": int(fill.levels_used),
                "status": "filled",
            }
        )
    return rows


def build_blotter_from_trades(trades: List[Dict[str, object]]) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    position = 0.0
    for idx, trade in enumerate(sorted(trades, key=lambda item: item.get("entry_ts", 0))):
        side = trade.get("side", "long")
        qty = float(trade.get("qty", 0.0))
        entry = float(trade.get("entry", trade.get("entry_price", 0.0)))
        exit_price = float(trade.get("exit", trade.get("exit_price", 0.0)))
        fees = float(trade.get("fees", 0.0))
        entry_fee = fees * 0.5
        exit_fee = fees - entry_fee
        entry_ts = int(trade.get("entry_ts", trade.get("ts_entry", 0)))
        exit_ts = int(trade.get("exit_ts", trade.get("ts_exit", entry_ts)))
        pnl = float(trade.get("pnl", 0.0))

        if side == "short":
            entry_side = "SELL"
            exit_side = "BUY"
            position -= qty
        else:
            entry_side = "BUY"
            exit_side = "SELL"
            position += qty

        rows.append(
            {
                "ts": entry_ts,
                "side": entry_side,
                "qty": qty,
                "price": entry,
                "fee": entry_fee,
                "pnl": None,
                "position": position,
                "status": "filled",
                "trade_id": f"trade-{idx + 1}",
            }
        )

        if side == "short":
            position += qty
        else:
            position -= qty

        rows.append(
            {
                "ts": exit_ts,
                "side": exit_side,
                "qty": qty,
                "price": exit_price,
                "fee": exit_fee,
                "pnl": pnl,
                "position": position,
                "status": "filled",
                "trade_id": f"trade-{idx + 1}",
            }
        )
    return rows


def build_positions_from_trades(
    bars: pl.DataFrame,
    trades: List[Dict[str, object]],
) -> List[Dict[str, object]]:
    if bars.is_empty():
        return []
    trades_sorted = sorted(trades, key=lambda trade: trade.get("entry_ts", 0))
    trade_idx = 0
    rows = []
    for row in bars.sort("bar_ts").iter_rows(named=True):
        ts = int(row["bar_ts"])
        position = 0.0
        avg_price = 0.0
        while trade_idx < len(trades_sorted) and ts > trades_sorted[trade_idx].get("exit_ts", 0):
            trade_idx += 1
        if trade_idx < len(trades_sorted):
            trade = trades_sorted[trade_idx]
            entry_ts = int(trade.get("entry_ts", 0))
            exit_ts = int(trade.get("exit_ts", entry_ts))
            if entry_ts <= ts <= exit_ts:
                qty = float(trade.get("qty", 0.0))
                entry = float(trade.get("entry", trade.get("entry_price", 0.0)))
                position = -qty if trade.get("side") == "short" else qty
                avg_price = entry
        close = float(row.get("close", 0.0))
        unrealized = (close - avg_price) * position if position != 0 else 0.0
        rows.append(
            {
                "ts": ts,
                "position_qty": position,
                "avg_price": avg_price,
                "unrealized_pnl": unrealized,
            }
        )
    return rows
