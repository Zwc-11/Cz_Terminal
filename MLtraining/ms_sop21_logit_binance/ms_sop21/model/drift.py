from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DriftStatus:
    fast: float
    slow: float
    drift: bool


class DriftDetector:
    """Fast/slow EWMA log-loss drift detector."""

    def __init__(self, fast_alpha: float = 0.08, slow_alpha: float = 0.01, trigger_ratio: float = 1.35) -> None:
        self.fast_alpha = fast_alpha
        self.slow_alpha = slow_alpha
        self.trigger_ratio = trigger_ratio
        self.fast = 0.0
        self.slow = 0.0
        self.initialized = False

    def update(self, loss: float) -> DriftStatus:
        if not self.initialized:
            self.fast = loss
            self.slow = loss
            self.initialized = True
        else:
            self.fast = (1.0 - self.fast_alpha) * self.fast + self.fast_alpha * loss
            self.slow = (1.0 - self.slow_alpha) * self.slow + self.slow_alpha * loss

        drift = self.fast > (self.slow * self.trigger_ratio)
        return DriftStatus(fast=self.fast, slow=self.slow, drift=drift)


class WeightCheckpoint:
    def __init__(self) -> None:
        self.best_score: float | None = None
        self.state: dict | None = None

    def maybe_update(self, score: float, state: dict) -> None:
        if self.best_score is None or score < self.best_score:
            self.best_score = score
            self.state = state

    def has_state(self) -> bool:
        return self.state is not None
