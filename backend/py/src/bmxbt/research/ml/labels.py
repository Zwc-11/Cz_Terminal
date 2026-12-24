"""Labels that carry resolve_ts (AUDIT.md Phase 8 non-negotiable #1).

Every label records *when* its outcome becomes known (``resolve_ts``). That single
field is what lets cross-validation purge a training sample whose outcome leaks
into a test fold. Unresolved samples (not enough future data) get label NaN and
resolve_ts = -1.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class LabelSet:
    event_ts: np.ndarray  # ts at which the observation/decision is made
    label: np.ndarray  # +1 / -1 / 0, NaN when unresolved
    resolve_ts: np.ndarray  # ts at which the outcome is known; -1 when unresolved
    forward_return: np.ndarray  # raw forward return (NaN when unavailable)

    def resolved_mask(self) -> np.ndarray:
        return self.resolve_ts >= 0


def forward_return_labels(ts: np.ndarray, close: np.ndarray, horizon: int = 1) -> LabelSet:
    """Sign of the ``horizon``-bar forward return. The label for bar i resolves at
    ts[i + horizon] -- the future bar whose close determines it."""
    if horizon < 1:
        raise ValueError("horizon must be >= 1")
    ts = np.asarray(ts, dtype=np.int64)
    close = np.asarray(close, dtype=float)
    n = len(close)
    label = np.full(n, np.nan)
    forward_return = np.full(n, np.nan)
    resolve_ts = np.full(n, -1, dtype=np.int64)
    for i in range(n - horizon):
        base = close[i]
        if base <= 0:
            continue
        ret = close[i + horizon] / base - 1.0
        forward_return[i] = ret
        label[i] = 1.0 if ret > 0 else (-1.0 if ret < 0 else 0.0)
        resolve_ts[i] = ts[i + horizon]
    return LabelSet(event_ts=ts, label=label, resolve_ts=resolve_ts, forward_return=forward_return)


def triple_barrier_labels(
    ts: np.ndarray,
    close: np.ndarray,
    up_pct: float,
    down_pct: float,
    max_horizon: int,
) -> LabelSet:
    """Triple-barrier labels: +1 if the up barrier is hit first, -1 if the down
    barrier is hit first, 0 on timeout. resolve_ts is the ts of the bar that
    resolved the label (the barrier touch, or the timeout bar)."""
    if up_pct <= 0 or down_pct <= 0:
        raise ValueError("up_pct and down_pct must be > 0")
    if max_horizon < 1:
        raise ValueError("max_horizon must be >= 1")
    ts = np.asarray(ts, dtype=np.int64)
    close = np.asarray(close, dtype=float)
    n = len(close)
    label = np.full(n, np.nan)
    forward_return = np.full(n, np.nan)
    resolve_ts = np.full(n, -1, dtype=np.int64)
    for i in range(n):
        entry = close[i]
        if entry <= 0:
            continue
        up = entry * (1.0 + up_pct)
        down = entry * (1.0 - down_pct)
        end = min(i + max_horizon, n - 1)
        for j in range(i + 1, end + 1):
            if close[j] >= up:
                label[i] = 1.0
                resolve_ts[i] = ts[j]
                forward_return[i] = close[j] / entry - 1.0
                break
            if close[j] <= down:
                label[i] = -1.0
                resolve_ts[i] = ts[j]
                forward_return[i] = close[j] / entry - 1.0
                break
        else:
            if i + max_horizon < n:  # a timeout needs its full horizon; until then nothing is known
                label[i] = 0.0
                resolve_ts[i] = ts[end]
                forward_return[i] = close[end] / entry - 1.0
    return LabelSet(event_ts=ts, label=label, resolve_ts=resolve_ts, forward_return=forward_return)
