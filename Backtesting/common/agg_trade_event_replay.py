from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np
import pandas as pd
import pyarrow.parquet as pq


@dataclass
class SimplePosition:
    qty: float = 0.0
    avg_price: float = 0.0


@dataclass
class SimplePortfolio:
    cash: float
    position: SimplePosition

    def equity(self, mark_price: float) -> float:
        return float(self.cash + (self.position.qty * mark_price))

    def apply_fill(self, side: int, qty: float, price: float, fee: float) -> Dict[str, float]:
        qty = float(qty)
        price = float(price)
        fee = float(fee)
        signed = float(side) * qty
        prev_qty = float(self.position.qty)
        prev_avg = float(self.position.avg_price)
        realized = 0.0

        if abs(prev_qty) < 1e-12 or np.sign(prev_qty) == np.sign(signed):
            new_qty = prev_qty + signed
            if abs(prev_qty) < 1e-12:
                new_avg = price
            else:
                new_avg = ((abs(prev_qty) * prev_avg) + (qty * price)) / max(abs(new_qty), 1e-12)
            self.position.qty = new_qty
            self.position.avg_price = 0.0 if abs(new_qty) < 1e-12 else new_avg
        else:
            closing = min(abs(prev_qty), qty)
            if prev_qty > 0:
                realized = closing * (price - prev_avg)
            else:
                realized = closing * (prev_avg - price)
            remaining = qty - closing
            new_qty = prev_qty + signed
            if abs(new_qty) < 1e-12:
                self.position.qty = 0.0
                self.position.avg_price = 0.0
            elif remaining > 1e-12 and np.sign(new_qty) == np.sign(signed):
                self.position.qty = new_qty
                self.position.avg_price = price
            else:
                self.position.qty = new_qty
                self.position.avg_price = prev_avg

        self.cash -= signed * price
        self.cash -= fee
        return {
            "realized_pnl": float(realized),
            "position_qty": float(self.position.qty),
            "avg_price": float(self.position.avg_price),
            "cash": float(self.cash),
        }


def load_trade_arrays_from_lake(lake_root: Path, symbol: str, start_day: str, end_day: str) -> Dict[str, np.ndarray]:
    base = lake_root / "dataset=aggTrades" / f"symbol={symbol}"
    if not base.exists():
        base = lake_root / "dataset=trades" / f"symbol={symbol}"
    if not base.exists():
        raise FileNotFoundError(f"Missing trade dataset for {symbol}: {base}")

    frames = []
    for day_dir in sorted(base.glob("date=*")):
        day = day_dir.name.split("date=", 1)[1]
        if day < start_day or day > end_day:
            continue
        for part in sorted(day_dir.glob("*.parquet")):
            table = pq.read_table(part, columns=["ts", "price", "qty", "side"])
            frames.append(table.to_pandas())
    if not frames:
        raise FileNotFoundError(f"No trade rows for {symbol} between {start_day} and {end_day}")

    df = pd.concat(frames, ignore_index=True).sort_values("ts").reset_index(drop=True)
    return {
        "ts": df["ts"].to_numpy(dtype=np.int64, copy=False),
        "price": df["price"].to_numpy(dtype=float, copy=False),
        "qty": df["qty"].to_numpy(dtype=float, copy=False),
        "side": df["side"].to_numpy(dtype=np.int8, copy=False),
    }


def run_schedule_on_trade_stream(
    *,
    symbol: str,
    trade_data: Dict[str, np.ndarray],
    signal_changes: Sequence[Sequence[float]],
    initial_cash: float = 100_000.0,
    fees_bps: float = 0.0,
    slippage_bps: float = 0.0,
    max_leverage: float = 1.0,
) -> Dict[str, Any]:
    """Trade a schedule at the first print at or after each change. The stamps must be the moments
    of the decisions (common/schedule.py); the opening time of the deciding bar would give the
    account a full bar of the future."""
    ts_arr = np.asarray(trade_data["ts"], dtype=np.int64)
    px_arr = np.asarray(trade_data["price"], dtype=float)

    ordered_changes = sorted(
        ([int(item[0]), float(item[1])] for item in signal_changes if len(item) == 2),
        key=lambda item: int(item[0]),
    )
    fee_rate = float(fees_bps) / 10_000.0
    slip_rate = float(slippage_bps) / 10_000.0

    portfolio = SimplePortfolio(cash=float(initial_cash), position=SimplePosition())
    blotter: List[Dict[str, Any]] = []
    positions: List[Dict[str, Any]] = []
    equity_rows: List[Dict[str, Any]] = []

    pending_idx = 0
    for ts, raw_price in zip(ts_arr, px_arr):
        while pending_idx < len(ordered_changes) and int(ordered_changes[pending_idx][0]) <= int(ts):
            target_qty = float(ordered_changes[pending_idx][1])
            equity_now = portfolio.equity(float(raw_price))
            if raw_price <= 0.0 or equity_now <= 0.0:
                max_pos_qty = 0.0
            else:
                max_pos_qty = float(max((equity_now * float(max_leverage)) / float(raw_price), 0.0))
            target_capped = float(np.clip(target_qty, -max_pos_qty, max_pos_qty))
            delta_qty = float(target_capped - portfolio.position.qty)
            pending_idx += 1
            if abs(delta_qty) < 1e-12:
                continue

            fill_price = float(raw_price) * (1.0 + slip_rate) if delta_qty > 0.0 else float(raw_price) * (1.0 - slip_rate)
            fee = abs(delta_qty) * fill_price * fee_rate
            update = portfolio.apply_fill(1 if delta_qty > 0.0 else -1, abs(delta_qty), fill_price, fee)
            blotter.append(
                {
                    "ts": int(ts),
                    "symbol": symbol,
                    "side": "BUY" if delta_qty > 0.0 else "SELL",
                    "qty": float(abs(delta_qty)),
                    "price": float(fill_price),
                    "fee": float(fee),
                    "requested_target_qty": float(target_qty),
                    "executed_target_qty": float(target_capped),
                    "realized_pnl": float(update["realized_pnl"]),
                }
            )
            positions.append(
                {
                    "ts": int(ts),
                    "position_qty": float(update["position_qty"]),
                    "avg_price": float(update["avg_price"]),
                    "cash": float(update["cash"]),
                }
            )

        equity_rows.append({"ts": int(ts), "equity": float(portfolio.equity(float(raw_price)))})

    equity_df = pd.DataFrame(equity_rows)
    equity_series = pd.Series(equity_df["equity"].to_numpy(dtype=float), index=pd.to_datetime(equity_df["ts"], unit="ms", utc=True))
    total_return = float(equity_series.iloc[-1] / equity_series.iloc[0] - 1.0) if len(equity_series) else 0.0
    dd = (equity_series / equity_series.cummax()) - 1.0 if len(equity_series) else pd.Series(dtype=float)
    max_drawdown = float(dd.min()) if len(dd) else 0.0
    daily = equity_series.resample("1D").last().dropna().pct_change().dropna()
    sharpe = 0.0
    if len(daily) > 1 and float(daily.std(ddof=0)) > 0.0:
        sharpe = float((daily.mean() / daily.std(ddof=0)) * np.sqrt(365.0))

    return {
        "symbol": symbol,
        "initial_cash": float(initial_cash),
        "fees_bps": float(fees_bps),
        "slippage_bps": float(slippage_bps),
        "max_leverage": float(max_leverage),
        "events_processed": int(len(ts_arr)),
        "blotter": blotter,
        "positions": positions,
        "equity": equity_rows,
        "metrics": {
            "total_return": total_return,
            "sharpe": sharpe,
            "max_drawdown": max_drawdown,
            "trade_count": int(len(blotter)),
        },
    }
