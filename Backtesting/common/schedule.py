"""Target positions as a schedule that no executor can trade too early.

Every change is stamped with the moment it was decided. Bars are stamped with their opening time,
and a decision needs their close, so a decision on a bar is stamped one bar later. All executors in
this repository apply a change at the first trade, book or bar at or after its stamp.
"""

from __future__ import annotations

from typing import Dict, List, Sequence

import numpy as np


def decided_changes(
    bar_open_ts: Sequence[int],
    side: Sequence[float],
    *,
    bar_ms: int,
    qty: float | None = None,
    notional_usd: float | None = None,
    close: Sequence[float] | None = None,
    flat_at: int | None = None,
) -> List[List[float]]:
    """``[moment, target quantity]`` for each change of ``side``, decided on closed bars.

    Give ``qty``, or ``notional_usd`` with ``close``: then the quantity comes from the price of the
    bar that decided it, never from an average that contains later prices, and stays until the side
    changes. ``flat_at`` is a moment fixed beforehand at which the position is closed; whatever is
    decided from then on is not traded.
    """
    if (qty is None) == (notional_usd is None):
        raise ValueError("give either qty or notional_usd")
    if notional_usd is not None and close is None:
        raise ValueError("a notional needs the closing prices")
    if len(bar_open_ts) != len(side) or (close is not None and len(close) != len(side)):
        raise ValueError("every bar needs a side and a price")
    changes: List[List[float]] = []
    last_side, last_target = 0.0, 0.0
    for i, (opened, wanted) in enumerate(zip(bar_open_ts, side)):
        moment = int(opened) + int(bar_ms)
        if flat_at is not None and moment >= flat_at:
            break
        if float(wanted) == last_side:
            continue
        last_side = float(wanted)
        size = float(qty) if qty is not None else float(notional_usd) / max(float(close[i]), 1e-12)
        target = last_side * size
        if target != last_target:
            changes.append([moment, target])
            last_target = target
    if flat_at is not None and last_target != 0.0:
        changes.append([int(flat_at), 0.0])
    return changes


def fast_bar_replay(
    bar_open_ts: np.ndarray,
    open_px: np.ndarray,
    close_px: np.ndarray,
    changes: Sequence[Sequence[float]],
    *,
    cost_rate: float,
    initial_cash: float = 100_000.0,
) -> Dict[str, np.ndarray]:
    """Bar by bar account of a schedule. A change trades at the open of the first bar at or after
    its stamp: the closing price that decided it can no longer be had."""
    ordered = sorted((int(c[0]), i, float(c[1])) for i, c in enumerate(changes) if len(c) == 2)
    stamps = np.array([c[0] for c in ordered], dtype=np.int64)
    targets = np.array([0.0] + [c[2] for c in ordered], dtype=float)
    position = targets[np.searchsorted(stamps, bar_open_ts, side="right")]
    before = np.concatenate(([0.0], position[:-1]))
    last_close = np.concatenate((open_px[:1], close_px[:-1]))
    delta = position - before
    cost = np.abs(delta) * open_px * cost_rate
    pnl = before * (open_px - last_close) + position * (close_px - open_px) - cost
    return {
        "position": position,
        "delta_qty": delta,
        "execution_cost": cost,
        "pnl": pnl,
        "equity": initial_cash + np.cumsum(pnl),
    }
