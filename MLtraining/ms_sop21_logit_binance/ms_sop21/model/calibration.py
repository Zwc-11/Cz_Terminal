from __future__ import annotations

import math
import random


EPS = 1e-12


class OnlineBinCalibrator:
    """Simple online probability calibration via bin frequencies."""

    def __init__(self, bins: int = 20) -> None:
        self.bins = bins
        self.counts = [0] * bins
        self.positives = [0] * bins

    def _idx(self, p: float) -> int:
        p_clamped = min(0.999999, max(0.0, p))
        return min(self.bins - 1, int(p_clamped * self.bins))

    def update(self, p: float, y: int) -> None:
        i = self._idx(p)
        self.counts[i] += 1
        if y > 0:
            self.positives[i] += 1

    def calibrate(self, p: float) -> float:
        i = self._idx(p)
        # Laplace smoothing.
        return (self.positives[i] + 1.0) / (self.counts[i] + 2.0)


class BrierEWMA:
    def __init__(self, alpha: float = 0.02) -> None:
        self.alpha = alpha
        self.value = 0.25
        self.initialized = False

    def update(self, p: float, y: int) -> float:
        target = 1.0 if y > 0 else 0.0
        brier = (p - target) ** 2
        if not self.initialized:
            self.value = brier
            self.initialized = True
        else:
            self.value = (1.0 - self.alpha) * self.value + self.alpha * brier
        return self.value


class EnsembleWeighter:
    """Weights model outputs inversely to recent Brier scores."""

    def __init__(self, alpha: float = 0.02) -> None:
        self.brier_60 = BrierEWMA(alpha=alpha)
        self.brier_300 = BrierEWMA(alpha=alpha)

    def update(self, horizon_s: int, p: float, y: int) -> None:
        if horizon_s <= 60:
            self.brier_60.update(p, y)
        else:
            self.brier_300.update(p, y)

    def alpha_for_60(self) -> float:
        w60 = 1.0 / (self.brier_60.value + EPS)
        w300 = 1.0 / (self.brier_300.value + EPS)
        return w60 / (w60 + w300)


class ThresholdBandit:
    """Thompson-sampling bandit over threshold arms."""

    def __init__(self, arms: list[tuple[float, float]]) -> None:
        self.arms = arms
        self.a = [1.0 for _ in arms]
        self.b = [1.0 for _ in arms]
        self.current_arm = 0

    def select_arm(self) -> int:
        best_idx = 0
        best_sample = -1.0
        for i in range(len(self.arms)):
            sample = random.betavariate(self.a[i], self.b[i])
            if sample > best_sample:
                best_idx = i
                best_sample = sample
        self.current_arm = best_idx
        return best_idx

    def update(self, arm_idx: int, reward: float) -> None:
        if reward > 0:
            self.a[arm_idx] += 1.0
        else:
            self.b[arm_idx] += 1.0
