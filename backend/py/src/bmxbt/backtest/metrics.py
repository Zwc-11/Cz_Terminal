from __future__ import annotations

import math
from typing import Dict, List

import polars as pl


def _safe_float(value: float | int | None) -> float:
    if value is None:
        return 0.0
    return float(value)


def compute_metrics(
    equity: pl.DataFrame,
    trades: List[Dict[str, object]],
    positions: pl.DataFrame,
    tf_ms: int,
) -> Dict[str, float]:
    if equity.is_empty():
        return {
            "total_return": 0.0,
            "cagr": 0.0,
            "vol": 0.0,
            "sharpe": 0.0,
            "sortino": 0.0,
            "max_drawdown": 0.0,
            "calmar": 0.0,
            "win_rate": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "profit_factor": 0.0,
            "exposure_time": 0.0,
            "trades_per_day": 0.0,
            "best_trade": 0.0,
            "worst_trade": 0.0,
            "turnover": 0.0,
            "avg_holding_bars": 0.0,
        }

    equity_series = equity.get_column("equity")
    start_equity = float(equity_series[0])
    end_equity = float(equity_series[-1])
    total_return = (end_equity / start_equity) - 1 if start_equity != 0 else 0.0

    start_ts = int(equity.get_column("ts")[0])
    end_ts = int(equity.get_column("ts")[-1])
    elapsed_years = max((end_ts - start_ts) / (365 * 24 * 3600 * 1000), 1e-9)
    cagr = (end_equity / start_equity) ** (1 / elapsed_years) - 1 if start_equity > 0 else 0.0

    returns = equity_series.pct_change().drop_nulls()
    mean_ret = returns.mean() if returns.len() else 0.0
    std_ret = returns.std() if returns.len() else 0.0
    periods_per_year = (365 * 24 * 3600 * 1000) / tf_ms
    vol = std_ret * math.sqrt(periods_per_year) if std_ret is not None else 0.0
    sharpe = (
        (mean_ret / std_ret) * math.sqrt(periods_per_year)
        if std_ret and std_ret > 0
        else 0.0
    )

    downside = returns.filter(returns < 0)
    downside_std = downside.std() if downside.len() else 0.0
    sortino = (
        (mean_ret / downside_std) * math.sqrt(periods_per_year)
        if downside_std and downside_std > 0
        else 0.0
    )

    max_drawdown = float(equity.get_column("drawdown").min())
    calmar = cagr / abs(max_drawdown) if max_drawdown < 0 else 0.0

    pnls = [float(row.get("pnl", 0.0)) for row in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    win_rate = len(wins) / len(pnls) if pnls else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    profit_factor = sum(wins) / abs(sum(losses)) if losses else 0.0
    best_trade = max(pnls) if pnls else 0.0
    worst_trade = min(pnls) if pnls else 0.0

    exposure_time = 0.0
    if positions is not None and not positions.is_empty():
        exposure_time = (
            positions.filter(pl.col("position_qty") != 0).height / positions.height
        )

    days = max((end_ts - start_ts) / (24 * 3600 * 1000), 1e-9)
    trades_per_day = len(pnls) / days if days > 0 else 0.0

    turnover = 0.0
    holding_bars = []
    for trade in trades:
        qty = _safe_float(trade.get("qty"))
        turnover += qty * _safe_float(trade.get("entry_price"))
        turnover += qty * _safe_float(trade.get("exit_price"))
        ts_entry = int(trade.get("ts_entry", 0))
        ts_exit = int(trade.get("ts_exit", ts_entry))
        holding_bars.append((ts_exit - ts_entry) / tf_ms)
    avg_holding_bars = sum(holding_bars) / len(holding_bars) if holding_bars else 0.0

    return {
        "total_return": total_return,
        "cagr": cagr,
        "vol": vol,
        "sharpe": sharpe,
        "sortino": sortino,
        "max_drawdown": max_drawdown,
        "calmar": calmar,
        "win_rate": win_rate,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "profit_factor": profit_factor,
        "exposure_time": exposure_time,
        "trades_per_day": trades_per_day,
        "best_trade": best_trade,
        "worst_trade": worst_trade,
        "turnover": turnover,
        "avg_holding_bars": avg_holding_bars,
    }
