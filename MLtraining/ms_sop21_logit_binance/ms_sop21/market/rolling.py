from __future__ import annotations

import statistics
from collections import deque
from dataclasses import dataclass
from typing import Iterable


@dataclass
class TimedValue:
    ts_ms: int
    value: float


class RollingSeries:
    """Small helper for exact-time rolling windows."""

    def __init__(self, maxlen: int = 10_000) -> None:
        self._data: deque[TimedValue] = deque(maxlen=maxlen)

    def append(self, ts_ms: int, value: float) -> None:
        self._data.append(TimedValue(ts_ms=ts_ms, value=value))

    def values_since(self, cutoff_ms: int) -> list[float]:
        return [x.value for x in self._data if x.ts_ms >= cutoff_ms]

    def prune(self, cutoff_ms: int) -> None:
        while self._data and self._data[0].ts_ms < cutoff_ms:
            self._data.popleft()

    def sum_since(self, cutoff_ms: int) -> float:
        return sum(self.values_since(cutoff_ms))

    def mean_since(self, cutoff_ms: int) -> float:
        vals = self.values_since(cutoff_ms)
        if not vals:
            return 0.0
        return sum(vals) / len(vals)

    def median_since(self, cutoff_ms: int) -> float:
        vals = self.values_since(cutoff_ms)
        if not vals:
            return 0.0
        return float(statistics.median(vals))

    def __len__(self) -> int:
        return len(self._data)


def autocorr_lag1(values: Iterable[float]) -> float:
    vals = list(values)
    n = len(vals)
    if n < 3:
        return 0.0
    mean_val = sum(vals) / n
    num = 0.0
    den = 0.0
    for i in range(1, n):
        num += (vals[i] - mean_val) * (vals[i - 1] - mean_val)
    for v in vals:
        den += (v - mean_val) ** 2
    if den <= 0.0:
        return 0.0
    return num / den


def max_run_length(signs: Iterable[int]) -> int:
    best = 0
    current = 0
    prev = 0
    for s in signs:
        if s == 0:
            current = 0
            prev = 0
            continue
        if s == prev:
            current += 1
        else:
            current = 1
            prev = s
        if current > best:
            best = current
    return best
