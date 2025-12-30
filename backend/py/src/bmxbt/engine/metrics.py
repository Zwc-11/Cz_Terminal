from __future__ import annotations

from typing import Dict, Iterable, List

import polars as pl

from bmxbt.backtest.metrics import compute_metrics as _compute_metrics


def compute_metrics(
    equity: pl.DataFrame,
    trades: List[Dict[str, object]],
    positions: pl.DataFrame,
    tf_ms: int,
) -> Dict[str, float]:
    return _compute_metrics(equity, trades, positions, tf_ms)


def sharpe_ratio(returns: Iterable[float], periods_per_year: float) -> float:
    values = list(returns)
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    std = variance ** 0.5
    if std == 0:
        return 0.0
    return (mean / std) * (periods_per_year ** 0.5)


def sortino_ratio(returns: Iterable[float], periods_per_year: float) -> float:
    values = list(returns)
    if not values:
        return 0.0
    mean = sum(values) / len(values)
    downside = [value for value in values if value < 0]
    if not downside:
        return 0.0
    variance = sum(value ** 2 for value in downside) / len(downside)
    std = variance ** 0.5
    if std == 0:
        return 0.0
    return (mean / std) * (periods_per_year ** 0.5)


def profit_factor(pnls: Iterable[float]) -> float:
    gains = [value for value in pnls if value > 0]
    losses = [value for value in pnls if value < 0]
    if not losses:
        return 0.0
    return sum(gains) / abs(sum(losses))
