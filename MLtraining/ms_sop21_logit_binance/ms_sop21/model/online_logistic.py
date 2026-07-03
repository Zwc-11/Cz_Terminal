from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


EPS = 1e-12


@dataclass
class UpdateResult:
    p: float
    loss: float


class OnlineLogisticFTRL:
    """FTRL-Proximal online logistic regression."""

    def __init__(
        self,
        dim: int,
        alpha: float = 0.06,
        beta: float = 1.0,
        l1: float = 0.0,
        l2: float = 1e-4,
        name: str = "model",
    ) -> None:
        self.dim = dim
        self.alpha = alpha
        self.beta = beta
        self.l1 = l1
        self.l2 = l2
        self.name = name

        self.z = np.zeros(dim, dtype=np.float64)
        self.n = np.zeros(dim, dtype=np.float64)
        self.z_bias = 0.0
        self.n_bias = 0.0
        self.updates = 0

    def _weights(self) -> tuple[np.ndarray, float]:
        w = np.zeros(self.dim, dtype=np.float64)
        mask = np.abs(self.z) > self.l1
        denom = (self.beta + np.sqrt(self.n)) / self.alpha + self.l2
        w[mask] = -(self.z[mask] - np.sign(self.z[mask]) * self.l1) / denom[mask]

        if abs(self.z_bias) <= self.l1:
            b = 0.0
        else:
            b = -(
                self.z_bias - math.copysign(self.l1, self.z_bias)
            ) / (((self.beta + math.sqrt(self.n_bias)) / self.alpha) + self.l2)

        return w, b

    @staticmethod
    def _sigmoid(x: float) -> float:
        if x >= 0:
            z = math.exp(-x)
            return 1.0 / (1.0 + z)
        z = math.exp(x)
        return z / (1.0 + z)

    def predict_proba(self, x: np.ndarray) -> float:
        w, b = self._weights()
        logit = float(np.dot(w, x) + b)
        return self._sigmoid(logit)

    def update(self, x: np.ndarray, y: int) -> UpdateResult:
        y_val = 1.0 if y > 0 else 0.0
        w, b = self._weights()

        logit = float(np.dot(w, x) + b)
        p = self._sigmoid(logit)

        # Logistic loss with epsilon safety.
        loss = -(
            y_val * math.log(max(p, EPS)) + (1.0 - y_val) * math.log(max(1.0 - p, EPS))
        ) + 0.5 * self.l2 * float(np.dot(w, w))

        g_scalar = p - y_val
        g = g_scalar * x

        sigma = (np.sqrt(self.n + g * g) - np.sqrt(self.n)) / self.alpha
        self.z += g - sigma * w
        self.n += g * g

        g_b = g_scalar
        sigma_b = (math.sqrt(self.n_bias + g_b * g_b) - math.sqrt(self.n_bias)) / self.alpha
        self.z_bias += g_b - sigma_b * b
        self.n_bias += g_b * g_b

        self.updates += 1
        return UpdateResult(p=p, loss=loss)

    def get_weights(self) -> tuple[np.ndarray, float]:
        return self._weights()

    def export_state(self) -> dict:
        return {
            "z": self.z.tolist(),
            "n": self.n.tolist(),
            "z_bias": self.z_bias,
            "n_bias": self.n_bias,
            "updates": self.updates,
            "dim": self.dim,
            "name": self.name,
        }

    def import_state(self, state: dict) -> None:
        self.z = np.array(state["z"], dtype=np.float64)
        self.n = np.array(state["n"], dtype=np.float64)
        self.z_bias = float(state["z_bias"])
        self.n_bias = float(state["n_bias"])
        self.updates = int(state.get("updates", 0))
