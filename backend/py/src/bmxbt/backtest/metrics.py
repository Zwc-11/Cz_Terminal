from __future__ import annotations

import math
from typing import Dict, List

import polars as pl

# Crypto trades 24/7/365, so returns are annualized on a 365-day basis. This is the
# single Sharpe/vol convention for the whole codebase (AUDIT.md Phase 3 / Phase 4 #23):
# resample equity to one point per UTC day, then annualize daily returns by sqrt(365).
ANNUALIZATION_DAYS = 365.0

# profit_factor when a run has winners but zero losers. A perfect run must rank ABOVE
# ordinary runs (the old code returned 0.0, sorting perfect runs last). We use a large
# finite sentinel rather than +inf so results stay JSON-serializable.
PROFIT_FACTOR_NO_LOSS = 1.0e9

_MS_PER_DAY = 24 * 3600 * 1000


def _safe_float(value: float | int | None) -> float:
    if value is None:
        return 0.0
    return float(value)


def annualized_sharpe_from_returns(
    returns: List[float], periods_per_year: float = ANNUALIZATION_DAYS
) -> float:
    """Annualized Sharpe of an already-periodic return series (one shared helper)."""
    values = [float(r) for r in returns]
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    std = variance ** 0.5
    if std <= 0:
        return 0.0
    return (mean / std) * math.sqrt(periods_per_year)


def _daily_equity(equity: pl.DataFrame) -> pl.Series:
    """Last equity value per UTC day, so return stats are time-based not event-based."""
    if equity.is_empty() or "ts" not in equity.columns or "equity" not in equity.columns:
        return pl.Series("equity", [], dtype=pl.Float64)
    df = equity.select(["ts", "equity"]).sort("ts")
    df = df.with_columns((pl.col("ts") // _MS_PER_DAY).alias("_day"))
    daily = df.group_by("_day").agg(pl.col("equity").last()).sort("_day")
    return daily.get_column("equity")


def daily_returns_of(ts: List[int], equity: List[float]) -> List[float]:
    """Return of every UTC day of an equity curve, whatever the spacing of its points."""
    last: Dict[int, float] = {}
    for when, value in zip(ts, equity):
        last[int(when) // _MS_PER_DAY] = float(value)
    values = [last[day] for day in sorted(last)]
    if equity:
        values.insert(0, float(equity[0]))
    return [b / a - 1.0 for a, b in zip(values, values[1:]) if a > 0]


def _empty_metrics() -> Dict[str, float]:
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
        "equity_nonpositive": 0.0,
    }


def compute_metrics(
    equity: pl.DataFrame,
    trades: List[Dict[str, object]],
    positions: pl.DataFrame,
    tf_ms: int,
) -> Dict[str, float]:
    if equity.is_empty():
        return _empty_metrics()

    equity_series = equity.get_column("equity")
    start_equity = float(equity_series[0])
    end_equity = float(equity_series[-1])
    total_return = (end_equity / start_equity) - 1 if start_equity != 0 else 0.0

    start_ts = int(equity.get_column("ts")[0])
    end_ts = int(equity.get_column("ts")[-1])
    elapsed_years = max((end_ts - start_ts) / (365 * 24 * 3600 * 1000), 1e-9)

    # Negative/zero terminal equity makes (end/start)**(1/years) complex in Python and
    # previously crashed JSON serialization. Guard it: CAGR is undefined once equity is
    # wiped out, so report a total loss and flag it.
    equity_nonpositive = 0.0
    if start_equity > 0 and end_equity > 0:
        cagr = (end_equity / start_equity) ** (1 / elapsed_years) - 1
    else:
        cagr = -1.0
        equity_nonpositive = 1.0

    # Time-based (daily) return stats -- not event-stride -- so Sharpe/vol/sortino are
    # comparable across runs regardless of event density.
    daily_equity = _daily_equity(equity)
    daily_returns = daily_equity.pct_change().drop_nulls()
    ann = math.sqrt(ANNUALIZATION_DAYS)
    mean_ret = daily_returns.mean() if daily_returns.len() else 0.0
    std_ret = daily_returns.std() if daily_returns.len() else 0.0
    vol = (std_ret or 0.0) * ann
    sharpe = (mean_ret / std_ret) * ann if std_ret and std_ret > 0 else 0.0

    downside = daily_returns.filter(daily_returns < 0)
    downside_std = downside.std() if downside.len() else 0.0
    sortino = (mean_ret / downside_std) * ann if downside_std and downside_std > 0 else 0.0

    max_drawdown = float(equity.get_column("drawdown").min())
    calmar = cagr / abs(max_drawdown) if max_drawdown < 0 else 0.0

    pnls = [float(row.get("pnl", 0.0)) for row in trades]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    win_rate = len(wins) / len(pnls) if pnls else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = sum(losses) / len(losses) if losses else 0.0
    if losses:
        profit_factor = sum(wins) / abs(sum(losses))
    elif wins:
        profit_factor = PROFIT_FACTOR_NO_LOSS
    else:
        profit_factor = 0.0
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
        "equity_nonpositive": equity_nonpositive,
    }
