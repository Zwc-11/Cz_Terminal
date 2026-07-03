from __future__ import annotations

import random


class ExponentialBackoff:
    def __init__(
        self,
        min_seconds: float = 1.0,
        max_seconds: float = 60.0,
        factor: float = 2.0,
        jitter: float = 0.2,
    ) -> None:
        self.min_seconds = min_seconds
        self.max_seconds = max_seconds
        self.factor = factor
        self.jitter = jitter
        self._current = min_seconds

    def reset(self) -> None:
        self._current = self.min_seconds

    def next_sleep(self) -> float:
        base = self._current
        self._current = min(self.max_seconds, self._current * self.factor)
        delta = base * self.jitter
        return max(0.0, base + random.uniform(-delta, delta))
