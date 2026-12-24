from __future__ import annotations

from typing import Any, Dict, List, Tuple
import math
import numpy as np
import pandas as pd
from common.schedule import decided_changes

def _to_signal_changes(
    ts_ms: np.ndarray,
    position: np.ndarray,
    qty: float | None = None,
    *,
    notional_usd: float | None = None,
    known_price: np.ndarray | None = None,
) -> List[List[float]]:
    """For positions that are already lagged: ``position[i]`` was decided before bar ``i`` opened and
    is held during it. ``known_price[i]`` is the last price before that open. The position is closed
    when the last bar opens."""
    if ts_ms.size != position.size:
        raise ValueError("ts_ms and position must have same length")
    return decided_changes(
        ts_ms,
        position,
        bar_ms=0,
        qty=qty,
        notional_usd=notional_usd,
        close=known_price,
        flat_at=int(ts_ms[-1]) if ts_ms.size else None,
    )


def _assign_loss_reasons(
    *,
    trades: List[Dict[str, Any]],
    feat: pd.DataFrame,
    score: np.ndarray,
    threshold: float,
    hold_bars: int,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    ts_arr = feat["ts"].to_numpy(dtype=np.int64)
    close_arr = feat["close"].to_numpy(dtype=float)
    trend_arr = feat["trend_strength"].to_numpy(dtype=float)
    trend_long_arr = feat["trend_long"].to_numpy(dtype=float)
    trend_macro_arr = feat["trend_macro"].to_numpy(dtype=float)
    ret_regime_arr = feat["ret_regime"].to_numpy(dtype=float)
    volz_arr = feat["vol_z"].to_numpy(dtype=float)
    mom3_arr = feat["mom_3"].to_numpy(dtype=float)

    loss_pnls = [float(t.get("pnl", 0.0)) for t in trades if float(t.get("pnl", 0.0)) < 0.0]
    big_loss_threshold = float(np.quantile(loss_pnls, 0.10)) if loss_pnls else 0.0
    vol_spike_threshold = float(max(1.25, np.quantile(volz_arr, 0.85)))
    mom_extreme = float(np.quantile(np.abs(mom3_arr), 0.80))

    loss_rows: List[Dict[str, Any]] = []
    for idx, tr in enumerate(trades):
        pnl = float(tr.get("pnl", 0.0))
        if pnl >= 0.0:
            continue

        ts_entry = int(tr.get("ts_entry", 0))
        ts_exit = int(tr.get("ts_exit", ts_entry))
        side = str(tr.get("side", "")).lower()
        side_sign = 1.0 if side == "long" else -1.0

        entry_i = int(np.searchsorted(ts_arr, ts_entry, side="right") - 1)
        exit_i = int(np.searchsorted(ts_arr, ts_exit, side="right") - 1)
        entry_i = int(np.clip(entry_i, 0, len(ts_arr) - 1))
        exit_i = int(np.clip(exit_i, entry_i, len(ts_arr) - 1))

        duration_min = max((ts_exit - ts_entry) / 60000.0, 0.0)
        trend = float(trend_arr[entry_i])
        trend_anchor = float(
            trend_arr[entry_i]
            + 1.10 * trend_long_arr[entry_i]
            + 0.85 * trend_macro_arr[entry_i]
            + ret_regime_arr[entry_i]
        )
        vol_z = float(volz_arr[entry_i])
        mom3 = float(mom3_arr[entry_i])
        score_abs = float(abs(score[entry_i]))

        mae = 0.0
        mfe = 0.0
        if exit_i > entry_i and close_arr[entry_i] > 0:
            rel_path = np.log(close_arr[entry_i + 1 : exit_i + 1] / close_arr[entry_i]) * side_sign
            if rel_path.size > 0:
                mae = float(np.min(rel_path))
                mfe = float(np.max(rel_path))

        reasons: List[str] = []
        if pnl <= big_loss_threshold:
            reasons.append("large_loss_tail")
        if side_sign * trend_anchor <= 0.0:
            reasons.append("counter_trend_entry")
        if vol_z >= vol_spike_threshold:
            reasons.append("high_volatility_entry")
        if side_sign * mom3 > mom_extreme:
            reasons.append("late_chase_entry")
        if score_abs < (threshold * 1.10):
            reasons.append("low_signal_edge")
        if duration_min > float(hold_bars * 3):
            reasons.append("overheld_position")
        if mae < -0.004:
            reasons.append("adverse_move_after_entry")
        if not reasons:
            reasons.append("micro_noise_unclassified")

        loss_rows.append(
            {
                "trade_index": int(idx),
                "ts_entry": int(ts_entry),
                "ts_exit": int(ts_exit),
                "side": side,
                "pnl": float(pnl),
                "entry_price": float(tr.get("entry_price", 0.0)),
                "exit_price": float(tr.get("exit_price", 0.0)),
                "qty": float(tr.get("qty", 0.0)),
                "duration_min": float(duration_min),
                "entry_trend_strength": trend,
                "entry_trend_anchor": trend_anchor,
                "entry_vol_z": vol_z,
                "entry_mom_3": mom3,
                "entry_score_abs": score_abs,
                "mae_log_return": float(mae),
                "mfe_log_return": float(mfe),
                "primary_reason": reasons[0],
                "all_reasons": reasons,
            }
        )

    reason_stats: Dict[str, Dict[str, float]] = {}
    for row in loss_rows:
        reason = str(row["primary_reason"])
        bucket = reason_stats.setdefault(reason, {"count": 0.0, "pnl_sum": 0.0})
        bucket["count"] += 1.0
        bucket["pnl_sum"] += float(row["pnl"])

    total_losses = len(loss_rows)
    breakdown = []
    for reason, stats in reason_stats.items():
        count = int(stats["count"])
        avg_loss = float(stats["pnl_sum"] / stats["count"]) if stats["count"] > 0 else 0.0
        breakdown.append(
            {
                "reason": reason,
                "count": count,
                "pct_of_losing_trades": float((count / total_losses) if total_losses else 0.0),
                "avg_loss_pnl": avg_loss,
            }
        )
    breakdown.sort(key=lambda x: x["count"], reverse=True)

    worst = sorted(loss_rows, key=lambda x: x["pnl"])[:20]
    analysis = {
        "total_trades": int(len(trades)),
        "losing_trades": int(total_losses),
        "losing_trade_rate": float((total_losses / len(trades)) if trades else 0.0),
        "avg_loss_pnl": float(np.mean(loss_pnls)) if loss_pnls else 0.0,
        "median_loss_pnl": float(np.median(loss_pnls)) if loss_pnls else 0.0,
        "big_loss_threshold": float(big_loss_threshold),
        "reason_breakdown": breakdown,
        "worst_losses": worst,
    }
    return analysis, loss_rows


def _aggregate_chunk_metrics(
    *,
    daily_returns: List[float],
    trades: List[Dict[str, Any]],
    equity_points: List[Dict[str, float]],
) -> Dict[str, float]:
    daily = np.asarray(daily_returns, dtype=float) if daily_returns else np.asarray([], dtype=float)
    if daily.size == 0:
        daily = np.asarray([0.0], dtype=float)

    mu = float(np.mean(daily))
    sigma = float(np.std(daily))
    sharpe = 0.0 if sigma < 1e-12 else float((mu / sigma) * math.sqrt(365.0))
    total_return = float(np.prod(1.0 + daily) - 1.0)

    if equity_points:
        eq = np.asarray([float(p["equity"]) for p in equity_points], dtype=float)
        run_max = np.maximum.accumulate(eq)
        draw = np.where(run_max > 0, (eq - run_max) / run_max, 0.0)
        max_drawdown = float(np.min(draw))
    else:
        max_drawdown = 0.0

    pnl = np.asarray([float(t.get("pnl", 0.0)) for t in trades], dtype=float) if trades else np.asarray([], dtype=float)
    win = pnl[pnl > 0]
    loss = pnl[pnl < 0]
    gross_win = float(np.sum(win)) if win.size else 0.0
    gross_loss = float(-np.sum(loss)) if loss.size else 0.0
    profit_factor = float(gross_win / gross_loss) if gross_loss > 1e-12 else 0.0
    win_rate = float((win.size / pnl.size) if pnl.size else 0.0)

    avg_win = float(np.mean(win)) if win.size else 0.0
    avg_loss = float(np.mean(loss)) if loss.size else 0.0
    best_trade = float(np.max(pnl)) if pnl.size else 0.0
    worst_trade = float(np.min(pnl)) if pnl.size else 0.0

    return {
        "total_return": total_return,
        "sharpe": sharpe,
        "max_drawdown": max_drawdown,
        "profit_factor": profit_factor,
        "win_rate": win_rate,
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "best_trade": best_trade,
        "worst_trade": worst_trade,
    }


def _max_run(mask: np.ndarray) -> int:
    best = 0
    run = 0
    for x in mask:
        if bool(x):
            run += 1
            if run > best:
                best = run
        else:
            run = 0
    return int(best)


def _advanced_stats(
    *,
    daily_returns: List[float],
    trades: List[Dict[str, Any]],
    equity_points: List[Dict[str, float]],
) -> Dict[str, float]:
    daily = np.asarray(daily_returns, dtype=float) if daily_returns else np.asarray([], dtype=float)
    if daily.size == 0:
        daily = np.asarray([0.0], dtype=float)

    mu = float(np.mean(daily))
    sigma = float(np.std(daily))
    downside = daily[daily < 0.0]
    downside_std = float(np.std(downside)) if downside.size else 0.0
    sortino = 0.0 if downside_std < 1e-12 else float((mu / downside_std) * math.sqrt(365.0))
    q05 = float(np.quantile(daily, 0.05))
    q95 = float(np.quantile(daily, 0.95))
    cvar95 = float(np.mean(daily[daily <= q05])) if np.any(daily <= q05) else q05
    tail_ratio = float(q95 / abs(q05)) if abs(q05) > 1e-12 else 0.0
    omega_num = float(np.sum(np.maximum(daily, 0.0)))
    omega_den = float(np.sum(np.maximum(-daily, 0.0)))
    omega = float(omega_num / omega_den) if omega_den > 1e-12 else 0.0

    skew = 0.0
    kurt = 0.0
    if sigma > 1e-12:
        z = (daily - mu) / sigma
        skew = float(np.mean(z**3))
        kurt = float(np.mean(z**4))

    if equity_points:
        eq = np.asarray([float(p["equity"]) for p in equity_points], dtype=float)
        run_max = np.maximum.accumulate(eq)
        draw = np.where(run_max > 0, (eq - run_max) / run_max, 0.0)
        max_dd = float(np.min(draw))
        ulcer = float(np.sqrt(np.mean(draw**2)))
        total_ret = float((eq[-1] / eq[0]) - 1.0) if eq[0] > 0 else 0.0
        calmar = 0.0 if max_dd >= 0.0 else float(total_ret / abs(max_dd))
    else:
        max_dd = 0.0
        ulcer = 0.0
        calmar = 0.0

    pnl = np.asarray([float(t.get("pnl", 0.0)) for t in trades], dtype=float) if trades else np.asarray([], dtype=float)
    wins = pnl[pnl > 0.0]
    losses = pnl[pnl < 0.0]
    avg_win = float(np.mean(wins)) if wins.size else 0.0
    avg_loss = float(np.mean(losses)) if losses.size else 0.0
    win_rate = float(np.mean(pnl > 0.0)) if pnl.size else 0.0
    payoff_ratio = float(avg_win / abs(avg_loss)) if avg_loss < 0.0 else 0.0
    expectancy = float((win_rate * avg_win) + ((1.0 - win_rate) * avg_loss)) if pnl.size else 0.0
    kelly = 0.0
    if payoff_ratio > 1e-12:
        kelly = float(win_rate - ((1.0 - win_rate) / payoff_ratio))

    max_consec_losses = _max_run(pnl < 0.0) if pnl.size else 0
    max_consec_wins = _max_run(pnl > 0.0) if pnl.size else 0

    return {
        "daily_mean": mu,
        "daily_std": sigma,
        "sortino_daily": sortino,
        "calmar": calmar,
        "omega": omega,
        "var95": q05,
        "cvar95": cvar95,
        "tail_ratio_p95_p05": tail_ratio,
        "skew_daily": skew,
        "kurtosis_daily": kurt,
        "ulcer_index": ulcer,
        "max_drawdown": max_dd,
        "expectancy_per_trade": expectancy,
        "payoff_ratio": payoff_ratio,
        "kelly_fraction": kelly,
        "max_consecutive_losses": int(max_consec_losses),
        "max_consecutive_wins": int(max_consec_wins),
    }


def _day_trade_report(day_logs: List[Dict[str, Any]], min_day_trades: int) -> Dict[str, Any]:
    target = int(max(min_day_trades, 0))
    active = [d for d in day_logs if not d.get("skipped")]
    counts = np.asarray([int(d.get("trade_count", 0)) for d in active], dtype=int)
    if counts.size == 0:
        return {
            "target_min_day_trades": target,
            "active_days": 0,
            "min_trade_count": 0,
            "median_trade_count": 0.0,
            "mean_trade_count": 0.0,
            "coverage_ge_target": 0.0,
            "days_below_target": [],
        }
    below = [str(d.get("day")) for d in active if int(d.get("trade_count", 0)) < target]
    coverage = float(np.mean(counts >= target)) if target > 0 else 1.0
    return {
        "target_min_day_trades": target,
        "active_days": int(counts.size),
        "min_trade_count": int(np.min(counts)),
        "median_trade_count": float(np.median(counts)),
        "mean_trade_count": float(np.mean(counts)),
        "coverage_ge_target": coverage,
        "days_below_target": below,
    }


def _build_day_signal_changes(
    day_ts: np.ndarray,
    day_pos: np.ndarray,
    qty: float,
    *,
    bar_ms: int,
    notional_usd: float | None = None,
    day_close: np.ndarray | None = None,
) -> List[List[float]]:
    """One day's targets, each stamped with the close of the bar that decided it. The day ends flat:
    the last bar of the day is reserved for getting out."""
    if day_ts.size == 0:
        return []
    midnight = (int(day_ts[0]) // 86_400_000 + 1) * 86_400_000
    return decided_changes(
        day_ts,
        day_pos,
        bar_ms=bar_ms,
        qty=qty if notional_usd is None else None,
        notional_usd=notional_usd,
        close=day_close,
        flat_at=midnight - bar_ms,
    )
