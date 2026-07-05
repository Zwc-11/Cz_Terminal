"""Baseline gauntlet (AUDIT.md Phase 8 non-negotiable #3).

Nothing counts as a result unless it beats -- out-of-sample -- three baselines:
always-flat, random, and a logistic model on the obvious features. ``beats_baselines``
is the gate; the predictors produce the baseline scores to compare against.
"""

from __future__ import annotations

from typing import Dict

import numpy as np


def always_flat_prediction(n: int) -> np.ndarray:
    """A no-edge predictor: constant score => AUC 0.5."""
    return np.full(int(n), 0.5)


def random_prediction(n: int, *, seed: int = 0) -> np.ndarray:
    """Reproducible random scores in [0, 1)."""
    return np.random.default_rng(seed).random(int(n))


def logistic_baseline(
    x_train: np.ndarray,
    y_train: np.ndarray,
    x_test: np.ndarray,
    *,
    lr: float = 0.1,
    epochs: int = 500,
) -> np.ndarray:
    """Minimal, dependency-free logistic regression (batch gradient descent).
    Features are standardized on train; returns test-set probabilities. Weights
    start at zero, so the fit is deterministic. Labels must be in {0, 1}."""
    x_train = np.asarray(x_train, dtype=float)
    y_train = np.asarray(y_train, dtype=float)
    x_test = np.asarray(x_test, dtype=float)
    if x_train.ndim == 1:
        x_train = x_train.reshape(-1, 1)
        x_test = x_test.reshape(-1, 1)

    mu = x_train.mean(axis=0)
    sd = x_train.std(axis=0)
    sd[sd == 0] = 1.0
    x_tr = (x_train - mu) / sd
    x_te = (x_test - mu) / sd

    n, d = x_tr.shape
    w = np.zeros(d)
    b = 0.0
    for _ in range(epochs):
        p = 1.0 / (1.0 + np.exp(-(x_tr @ w + b)))
        error = p - y_train
        w -= lr * (x_tr.T @ error) / n
        b -= lr * error.mean()
    return 1.0 / (1.0 + np.exp(-(x_te @ w + b)))


def beats_baselines(
    candidate: float,
    baselines: Dict[str, float],
    *,
    direction: str = "max",
    margin: float = 0.0,
) -> bool:
    """True only if the candidate metric strictly beats every (finite) baseline by
    ``margin``. With no finite baseline to clear, returns False -- a number without
    a gauntlet is not a validated result."""
    if not np.isfinite(candidate):
        return False
    finite = {name: value for name, value in baselines.items() if np.isfinite(value)}
    if not finite:
        return False
    for value in finite.values():
        if direction == "max":
            if not candidate > value + margin:
                return False
        else:
            if not candidate < value - margin:
                return False
    return True
