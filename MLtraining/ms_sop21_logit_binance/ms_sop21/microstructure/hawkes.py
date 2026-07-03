from __future__ import annotations

import math


EPS = 1e-12


class DiscreteHawkesPair:
    """Lightweight discrete-time Hawkes approximation for buy/sell arrivals."""

    def __init__(self, mu: float = 0.1, alpha: float = 0.35, beta: float = 1.2) -> None:
        self.mu = mu
        self.alpha = alpha
        self.beta = beta
        self.lambda_buy = mu
        self.lambda_sell = mu

    def update(self, buy_count: int, sell_count: int, dt_s: float = 1.0) -> tuple[float, float]:
        decay = math.exp(-self.beta * dt_s)
        self.lambda_buy = self.mu + decay * (self.lambda_buy - self.mu) + self.alpha * max(0, buy_count)
        self.lambda_sell = self.mu + decay * (self.lambda_sell - self.mu) + self.alpha * max(0, sell_count)
        if self.lambda_buy < 0:
            self.lambda_buy = 0.0
        if self.lambda_sell < 0:
            self.lambda_sell = 0.0
        return self.lambda_buy, self.lambda_sell

    def imbalance(self) -> float:
        return (self.lambda_buy - self.lambda_sell) / (self.lambda_buy + self.lambda_sell + EPS)
