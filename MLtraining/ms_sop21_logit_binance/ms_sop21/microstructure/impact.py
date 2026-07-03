from __future__ import annotations

from collections import deque
from dataclasses import dataclass


EPS = 1e-12


@dataclass
class ImpactPoint:
    ts_ms: int
    delta_mid: float
    signed_volume: float


class RollingImpactEstimator:
    """Rolling Kyle-style impact: delta_mid ~= kappa * signed_volume."""

    def __init__(self, window_s: int) -> None:
        self.window_ms = window_s * 1000
        self.points: deque[ImpactPoint] = deque()
        self._sum_q2 = 0.0
        self._sum_qdm = 0.0

    def update(self, ts_ms: int, delta_mid: float, signed_volume: float) -> None:
        p = ImpactPoint(ts_ms=ts_ms, delta_mid=delta_mid, signed_volume=signed_volume)
        self.points.append(p)
        self._sum_q2 += signed_volume * signed_volume
        self._sum_qdm += signed_volume * delta_mid
        self._prune(ts_ms)

    def _prune(self, now_ms: int) -> None:
        cutoff = now_ms - self.window_ms
        while self.points and self.points[0].ts_ms < cutoff:
            old = self.points.popleft()
            self._sum_q2 -= old.signed_volume * old.signed_volume
            self._sum_qdm -= old.signed_volume * old.delta_mid

    @property
    def kappa(self) -> float:
        return self._sum_qdm / (self._sum_q2 + EPS)
