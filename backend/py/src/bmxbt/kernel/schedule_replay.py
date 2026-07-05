"""Target-position schedule replay: reference + vectorized kernel + dispatch."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class ScheduleReplayResult:
    equity: np.ndarray  # equity per trade
    position: np.ndarray  # active target position per trade
    fills_ts: np.ndarray  # ts of each position change
    fills_qty: np.ndarray  # signed delta traded
    fills_price: np.ndarray
    fills_fee: np.ndarray
    total_return: float  # percent
    fees_paid: float


def _empty_result(initial_cash: float) -> ScheduleReplayResult:
    empty_f = np.array([], dtype=float)
    return ScheduleReplayResult(
        equity=empty_f,
        position=empty_f,
        fills_ts=np.array([], dtype=np.int64),
        fills_qty=empty_f,
        fills_price=empty_f,
        fills_fee=empty_f,
        total_return=0.0,
        fees_paid=0.0,
    )


def replay_schedule_reference(
    trade_ts: np.ndarray,
    trade_price: np.ndarray,
    schedule_ts: np.ndarray,
    schedule_target: np.ndarray,
    fees_bps: float = 0.0,
    initial_cash: float = 100_000.0,
) -> ScheduleReplayResult:
    """Trusted, explicit-loop reference. Applies the most recent schedule target
    (schedule_ts <= trade_ts) at each trade; a target change executes a fill at the
    trade price with linear fees. Equity = cash + position * price."""
    trade_ts = np.asarray(trade_ts, dtype=np.int64)
    trade_price = np.asarray(trade_price, dtype=float)
    schedule_ts = np.asarray(schedule_ts, dtype=np.int64)
    schedule_target = np.asarray(schedule_target, dtype=float)
    n = len(trade_price)
    if n == 0:
        return _empty_result(initial_cash)

    fee_rate = fees_bps / 10_000.0
    m = len(schedule_ts)
    cash = float(initial_cash)
    pos = 0.0
    sched_idx = -1
    equity = np.empty(n)
    position = np.empty(n)
    fills_ts, fills_qty, fills_price, fills_fee = [], [], [], []
    fees_paid = 0.0
    for i in range(n):
        ts = int(trade_ts[i])
        price = float(trade_price[i])
        while sched_idx + 1 < m and int(schedule_ts[sched_idx + 1]) <= ts:
            sched_idx += 1
        target = float(schedule_target[sched_idx]) if sched_idx >= 0 else 0.0
        if target != pos:
            delta = target - pos
            fee = abs(delta) * price * fee_rate
            cash -= delta * price + fee
            fees_paid += fee
            pos = target
            fills_ts.append(ts)
            fills_qty.append(delta)
            fills_price.append(price)
            fills_fee.append(fee)
        position[i] = pos
        equity[i] = cash + pos * price

    total_return = (equity[-1] - initial_cash) / initial_cash * 100.0 if initial_cash else 0.0
    return ScheduleReplayResult(
        equity=equity,
        position=position,
        fills_ts=np.array(fills_ts, dtype=np.int64),
        fills_qty=np.array(fills_qty, dtype=float),
        fills_price=np.array(fills_price, dtype=float),
        fills_fee=np.array(fills_fee, dtype=float),
        total_return=float(total_return),
        fees_paid=float(fees_paid),
    )


def replay_schedule(
    trade_ts: np.ndarray,
    trade_price: np.ndarray,
    schedule_ts: np.ndarray,
    schedule_target: np.ndarray,
    fees_bps: float = 0.0,
    initial_cash: float = 100_000.0,
) -> ScheduleReplayResult:
    """Vectorized kernel: identical semantics to the reference, computed with numpy
    (searchsorted for the active target, cumsum for cash). This is the Backtesting
    agg-replay hot path and the FFI boundary the Rust kernel will implement."""
    trade_ts = np.asarray(trade_ts, dtype=np.int64)
    trade_price = np.asarray(trade_price, dtype=float)
    schedule_ts = np.asarray(schedule_ts, dtype=np.int64)
    schedule_target = np.asarray(schedule_target, dtype=float)
    n = len(trade_price)
    if n == 0:
        return _empty_result(initial_cash)

    fee_rate = fees_bps / 10_000.0
    if len(schedule_ts):
        idx = np.searchsorted(schedule_ts, trade_ts, side="right") - 1
        safe_idx = np.clip(idx, 0, len(schedule_target) - 1)
        target = np.where(idx >= 0, schedule_target[safe_idx], 0.0)
    else:
        target = np.zeros(n)
    prev = np.empty(n)
    prev[0] = 0.0
    prev[1:] = target[:-1]
    delta = target - prev
    fee = np.abs(delta) * trade_price * fee_rate
    cost = delta * trade_price + fee  # same grouping as the reference
    cash = initial_cash - np.cumsum(cost)
    equity = cash + target * trade_price

    fills_mask = delta != 0.0
    total_return = (equity[-1] - initial_cash) / initial_cash * 100.0 if initial_cash else 0.0
    return ScheduleReplayResult(
        equity=equity,
        position=target,
        fills_ts=trade_ts[fills_mask],
        fills_qty=delta[fills_mask],
        fills_price=trade_price[fills_mask],
        fills_fee=fee[fills_mask],
        total_return=float(total_return),
        fees_paid=float(fee.sum()),
    )


def run_schedule_replay(
    trade_ts: np.ndarray,
    trade_price: np.ndarray,
    schedule_ts: np.ndarray,
    schedule_target: np.ndarray,
    fees_bps: float = 0.0,
    initial_cash: float = 100_000.0,
    use_rust: bool = True,
) -> ScheduleReplayResult:
    """Dispatch to the Rust kernel when available, else the Python vectorized
    kernel. The Python path is a permanent fallback (AUDIT Phase 7): the Rust
    extension is an external dependency that may not be built in a given
    environment, and CI runs both once it exists."""
    if use_rust:
        try:
            import bmxbt_rs
        except ImportError:
            bmxbt_rs = None
        if bmxbt_rs is not None and hasattr(bmxbt_rs, "replay_schedule"):
            equity, position, f_ts, f_qty, f_px, f_fee, total_return, fees_paid = bmxbt_rs.replay_schedule(
                np.asarray(trade_ts, dtype=np.int64),
                np.asarray(trade_price, dtype=float),
                np.asarray(schedule_ts, dtype=np.int64),
                np.asarray(schedule_target, dtype=float),
                float(fees_bps),
                float(initial_cash),
            )
            return ScheduleReplayResult(
                equity=np.asarray(equity, dtype=float),
                position=np.asarray(position, dtype=float),
                fills_ts=np.asarray(f_ts, dtype=np.int64),
                fills_qty=np.asarray(f_qty, dtype=float),
                fills_price=np.asarray(f_px, dtype=float),
                fills_fee=np.asarray(f_fee, dtype=float),
                total_return=float(total_return),
                fees_paid=float(fees_paid),
            )
    return replay_schedule(trade_ts, trade_price, schedule_ts, schedule_target, fees_bps, initial_cash)
