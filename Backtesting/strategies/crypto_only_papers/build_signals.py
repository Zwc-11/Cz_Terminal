"""Prototype single-asset non-ML strategy bundle.

This module is not an exact replication of the user's requested ranked-paper set
(`copula`, `tech titans`, `volatility-managed momentum`, `uncertainty-risk`,
`dynamic grid`). It contains a mixed bundle of:

- one dynamic-grid implementation
- one adaptive dual-moving-average paper variant
- three timing-indicator variants from a separate Sensors paper

The file is kept for reproducibility of earlier experiments, but it must not be
presented as a faithful implementation of the ranked-paper list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List

import numpy as np
import pandas as pd


INITIAL_CAPITAL_USD = 100_000.0


@dataclass
class PaperSignalBuild:
    name: str
    paper: str
    family: str
    direction_mode: str
    position: np.ndarray
    metadata: Dict[str, Any]


def _ema(values: np.ndarray, span: int) -> np.ndarray:
    return pd.Series(values, dtype=float).ewm(span=int(span), adjust=False).mean().to_numpy(dtype=float)


def _rolling_mean(values: np.ndarray, window: int) -> np.ndarray:
    return pd.Series(values, dtype=float).rolling(int(window), min_periods=int(window)).mean().to_numpy(dtype=float)


def _rsi(close: np.ndarray, period: int = 14) -> np.ndarray:
    diff = np.diff(close, prepend=close[0])
    up = np.where(diff > 0.0, diff, 0.0)
    down = np.where(diff < 0.0, -diff, 0.0)
    avg_up = pd.Series(up, dtype=float).ewm(alpha=1.0 / float(period), adjust=False).mean().to_numpy(dtype=float)
    avg_down = pd.Series(down, dtype=float).ewm(alpha=1.0 / float(period), adjust=False).mean().to_numpy(dtype=float)
    rs = np.divide(avg_up, avg_down, out=np.zeros_like(avg_up), where=avg_down > 1e-12)
    return 100.0 - (100.0 / (1.0 + rs))


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int = 10) -> np.ndarray:
    prev_close = np.roll(close, 1)
    prev_close[0] = close[0]
    tr = np.maximum.reduce(
        [
            high - low,
            np.abs(high - prev_close),
            np.abs(low - prev_close),
        ]
    )
    return pd.Series(tr, dtype=float).ewm(alpha=1.0 / float(period), adjust=False).mean().to_numpy(dtype=float)


def _supertrend_direction(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    period: int = 10,
    multiplier: float = 3.0,
) -> np.ndarray:
    atr = _atr(high, low, close, period=period)
    hl2 = (high + low) / 2.0
    basic_upper = hl2 + (multiplier * atr)
    basic_lower = hl2 - (multiplier * atr)

    final_upper = basic_upper.copy()
    final_lower = basic_lower.copy()
    trend = np.ones_like(close, dtype=int)

    for i in range(1, close.size):
        if close[i - 1] <= final_upper[i - 1]:
            final_upper[i] = min(basic_upper[i], final_upper[i - 1])
        if close[i - 1] >= final_lower[i - 1]:
            final_lower[i] = max(basic_lower[i], final_lower[i - 1])

        if close[i] > final_upper[i - 1]:
            trend[i] = 1
        elif close[i] < final_lower[i - 1]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]
            if trend[i] > 0:
                final_upper[i] = min(final_upper[i], final_upper[i - 1])
            else:
                final_lower[i] = max(final_lower[i], final_lower[i - 1])
    return trend


def _lag_position(raw_position: np.ndarray) -> np.ndarray:
    out = np.roll(raw_position.astype(float), 1)
    out[0] = 0.0
    return out


def _build_rsi_cardwell(close: np.ndarray) -> PaperSignalBuild:
    rsi = _rsi(close, period=14)
    raw = np.zeros(close.size, dtype=float)
    state = 0.0
    for i in range(1, close.size):
        if not np.isfinite(rsi[i - 1]) or not np.isfinite(rsi[i]):
            raw[i] = state
            continue
        crossed_up = rsi[i - 1] <= 50.0 and rsi[i] > 50.0
        crossed_down = rsi[i - 1] >= 50.0 and rsi[i] < 50.0
        if crossed_up:
            state = 1.0
        elif crossed_down:
            state = 0.0
        raw[i] = state
    return PaperSignalBuild(
        name="rsi_cardwell_50_100_sensors_2023",
        paper="Effectiveness of the Relative Strength Index Signals in Timing the Cryptocurrency Market (Sensors, 2023)",
        family="timing_indicator",
        direction_mode="long_flat",
        position=_lag_position(raw),
        metadata={
            "indicator": "RSI",
            "period": 14,
            "entry_rule": "buy when RSI crosses above 50",
            "exit_rule": "exit when RSI crosses below 50",
            "paper_fidelity": "Exact signal family from paper; standard RSI-14 implementation.",
        },
    )


def _build_macd(close: np.ndarray) -> PaperSignalBuild:
    ema_fast = _ema(close, span=12)
    ema_slow = _ema(close, span=26)
    macd = ema_fast - ema_slow
    signal = _ema(macd, span=9)
    raw = np.where(macd > signal, 1.0, 0.0)
    return PaperSignalBuild(
        name="macd_timing_sensors_2023",
        paper="Effectiveness of the Relative Strength Index Signals in Timing the Cryptocurrency Market (Sensors, 2023)",
        family="timing_indicator",
        direction_mode="long_flat",
        position=_lag_position(raw),
        metadata={
            "indicator": "MACD",
            "fast_span": 12,
            "slow_span": 26,
            "signal_span": 9,
            "entry_rule": "long while MACD line is above signal line",
            "exit_rule": "flat while MACD line is below signal line",
            "paper_fidelity": "Exact signal family from paper; standard MACD(12,26,9) implementation.",
        },
    )


def _build_supertrend(high: np.ndarray, low: np.ndarray, close: np.ndarray) -> PaperSignalBuild:
    trend = _supertrend_direction(high, low, close, period=10, multiplier=3.0)
    raw = np.where(trend > 0, 1.0, 0.0)
    return PaperSignalBuild(
        name="supertrend_timing_sensors_2023",
        paper="Effectiveness of the Relative Strength Index Signals in Timing the Cryptocurrency Market (Sensors, 2023)",
        family="timing_indicator",
        direction_mode="long_flat",
        position=_lag_position(raw),
        metadata={
            "indicator": "Supertrend",
            "atr_period": 10,
            "multiplier": 3.0,
            "entry_rule": "long in bullish Supertrend regime",
            "exit_rule": "flat in bearish Supertrend regime",
            "paper_fidelity": "Exact signal family from paper; standard Supertrend(10,3) implementation.",
        },
    )


def _simulate_dual_ma_state(
    close: np.ndarray,
    fast_ma: np.ndarray,
    slow_ma: np.ndarray,
    trail_pct: float,
    take_profit_pct: float,
) -> np.ndarray:
    raw = np.zeros(close.size, dtype=float)
    state = 0.0
    entry = 0.0
    peak = 0.0
    trough = 0.0

    for i in range(1, close.size):
        price = float(close[i])
        fast = float(fast_ma[i])
        slow = float(slow_ma[i])
        if not (np.isfinite(price) and np.isfinite(fast) and np.isfinite(slow)):
            raw[i] = state
            continue

        bullish = fast > slow
        bearish = fast < slow

        if state == 0.0:
            if bullish:
                state = 1.0
                entry = price
                peak = price
            elif bearish:
                state = -1.0
                entry = price
                trough = price
        elif state > 0.0:
            peak = max(peak, price)
            hit_trail = price <= peak * (1.0 - trail_pct)
            hit_take = price >= entry * (1.0 + take_profit_pct)
            if bearish:
                state = -1.0
                entry = price
                trough = price
            elif hit_trail or hit_take:
                state = 0.0
                entry = 0.0
                peak = 0.0
        else:
            trough = min(trough, price)
            hit_trail = price >= trough * (1.0 + trail_pct)
            hit_take = price <= entry * (1.0 - take_profit_pct)
            if bullish:
                state = 1.0
                entry = price
                peak = price
            elif hit_trail or hit_take:
                state = 0.0
                entry = 0.0
                trough = 0.0

        raw[i] = state
    return raw


def _score_position(close: np.ndarray, position: np.ndarray, cost_rate: float) -> float:
    close = np.asarray(close, dtype=float)
    position = np.asarray(position, dtype=float)
    lag = _lag_position(position)
    ret = np.zeros(close.size, dtype=float)
    ret[1:] = lag[:-1] * ((close[1:] / close[:-1]) - 1.0)
    delta = np.diff(lag, prepend=0.0)
    ret -= np.abs(delta) * float(cost_rate)
    equity = np.cumprod(1.0 + ret)
    total_return = float(equity[-1] - 1.0) if equity.size else 0.0
    if equity.size:
        run_max = np.maximum.accumulate(equity)
        drawdown = np.where(run_max > 0.0, (equity - run_max) / run_max, 0.0)
        max_dd = float(np.min(drawdown))
    else:
        max_dd = 0.0
    return float(total_return + max_dd)


def _build_adaptive_dual_sma(close: np.ndarray, tf: str) -> PaperSignalBuild:
    bars_per_day_map = {"1m": 1440, "5m": 288, "15m": 96}
    bars_per_day = int(bars_per_day_map.get(tf, 96))
    lookback_bars = max(bars_per_day * 10, 400)
    reopt_bars = max(bars_per_day * 3, 96)

    short_candidates = [2, 4, 8]
    long_candidates = [20, 29, 40, 60]
    trail_candidates = [0.0017, 0.0035]
    take_candidates = [0.0179, 0.0300]
    baseline = (2, 29, 0.0017, 0.0179)
    cost_rate = 0.00051

    ma_cache: Dict[int, np.ndarray] = {
        w: _rolling_mean(close, window=w) for w in sorted(set(short_candidates + long_candidates))
    }

    fast_windows = np.full(close.size, baseline[0], dtype=int)
    slow_windows = np.full(close.size, baseline[1], dtype=int)
    trail_arr = np.full(close.size, baseline[2], dtype=float)
    take_arr = np.full(close.size, baseline[3], dtype=float)
    optimization_log: List[Dict[str, Any]] = []

    for start_idx in range(lookback_bars, close.size, reopt_bars):
        train_start = start_idx - lookback_bars
        train_end = start_idx
        best_score = -1e18
        best_params = baseline

        for short_w in short_candidates:
            for long_w in long_candidates:
                if short_w >= long_w:
                    continue
                fast = ma_cache[short_w][train_start:train_end]
                slow = ma_cache[long_w][train_start:train_end]
                if np.all(~np.isfinite(fast)) or np.all(~np.isfinite(slow)):
                    continue
                train_close = close[train_start:train_end]
                for trail_pct in trail_candidates:
                    for take_pct in take_candidates:
                        candidate_position = _simulate_dual_ma_state(
                            train_close,
                            fast,
                            slow,
                            trail_pct=trail_pct,
                            take_profit_pct=take_pct,
                        )
                        score = _score_position(train_close, candidate_position, cost_rate=cost_rate)
                        if score > best_score:
                            best_score = score
                            best_params = (short_w, long_w, trail_pct, take_pct)

        stop_idx = min(close.size, start_idx + reopt_bars)
        fast_windows[start_idx:stop_idx] = int(best_params[0])
        slow_windows[start_idx:stop_idx] = int(best_params[1])
        trail_arr[start_idx:stop_idx] = float(best_params[2])
        take_arr[start_idx:stop_idx] = float(best_params[3])
        optimization_log.append(
            {
                "segment_start_bar": int(start_idx),
                "segment_end_bar": int(stop_idx),
                "best_short_window": int(best_params[0]),
                "best_long_window": int(best_params[1]),
                "best_trailing_stop_pct": float(best_params[2]),
                "best_take_profit_pct": float(best_params[3]),
                "train_score": float(best_score),
            }
        )

    raw = np.zeros(close.size, dtype=float)
    state = 0.0
    entry = 0.0
    peak = 0.0
    trough = 0.0

    for i in range(1, close.size):
        price = float(close[i])
        fast = float(ma_cache[int(fast_windows[i])][i])
        slow = float(ma_cache[int(slow_windows[i])][i])
        trail_pct = float(trail_arr[i])
        take_pct = float(take_arr[i])
        if not (np.isfinite(price) and np.isfinite(fast) and np.isfinite(slow)):
            raw[i] = state
            continue

        bullish = fast > slow
        bearish = fast < slow

        if state == 0.0:
            if bullish:
                state = 1.0
                entry = price
                peak = price
            elif bearish:
                state = -1.0
                entry = price
                trough = price
        elif state > 0.0:
            peak = max(peak, price)
            hit_trail = price <= peak * (1.0 - trail_pct)
            hit_take = price >= entry * (1.0 + take_pct)
            if bearish:
                state = -1.0
                entry = price
                trough = price
            elif hit_trail or hit_take:
                state = 0.0
                entry = 0.0
                peak = 0.0
        else:
            trough = min(trough, price)
            hit_trail = price >= trough * (1.0 + trail_pct)
            hit_take = price <= entry * (1.0 - take_pct)
            if bullish:
                state = 1.0
                entry = price
                peak = price
            elif hit_trail or hit_take:
                state = 0.0
                entry = 0.0
                trough = 0.0

        raw[i] = state

    return PaperSignalBuild(
        name="adaptive_dual_sma_math_2025",
        paper="Adaptive Optimization of a Dual Moving Average Strategy for Automated Cryptocurrency Trading (Mathematics, 2025)",
        family="adaptive_trend",
        direction_mode="long_short",
        position=_lag_position(raw),
        metadata={
            "baseline_parameters": {
                "short_window": baseline[0],
                "long_window": baseline[1],
                "trailing_stop_pct": baseline[2],
                "take_profit_pct": baseline[3],
            },
            "candidate_short_windows": short_candidates,
            "candidate_long_windows": long_candidates,
            "candidate_trailing_stop_pct": trail_candidates,
            "candidate_take_profit_pct": take_candidates,
            "lookback_bars": int(lookback_bars),
            "reopt_bars": int(reopt_bars),
            "paper_fidelity": "Strategy family and baseline parameters match public paper text; walk-forward search is explicit grid search because the paper's optimizer internals are not fully public.",
            "optimization_segments": optimization_log,
        },
    )


def _build_dynamic_grid(close: np.ndarray, tf: str) -> PaperSignalBuild:
    step_map = {"1m": 0.0035, "5m": 0.0050, "15m": 0.0075}
    grid_step = float(step_map.get(tf, 0.0050))
    levels = 6
    reset_units = levels // 2

    raw = np.zeros(close.size, dtype=float)
    if close.size == 0:
        return PaperSignalBuild(
            name="dynamic_grid_2506_11921",
            paper="Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance (arXiv:2506.11921, 2025)",
            family="grid",
            direction_mode="long_only_inventory",
            position=raw,
            metadata={},
        )

    anchor = float(close[0])
    inventory_units = int(reset_units)
    prev_price = float(close[0])
    raw[0] = float(inventory_units / levels)

    for i in range(1, close.size):
        price = float(close[i])
        if not np.isfinite(price) or price <= 0.0:
            raw[i] = float(inventory_units / levels)
            continue

        upper_reset = anchor * ((1.0 + grid_step) ** (levels + 1))
        lower_reset = anchor / ((1.0 + grid_step) ** (levels + 1))
        if price >= upper_reset or price <= lower_reset:
            anchor = price
            inventory_units = int(reset_units)
            prev_price = price
            raw[i] = float(inventory_units / levels)
            continue

        prev_idx = int(np.floor(np.log(max(prev_price, 1e-12) / anchor) / np.log(1.0 + grid_step)))
        curr_idx = int(np.floor(np.log(price / anchor) / np.log(1.0 + grid_step)))
        delta_idx = curr_idx - prev_idx

        if delta_idx >= 1:
            inventory_units = max(0, inventory_units - min(delta_idx, inventory_units))
        elif delta_idx <= -1:
            inventory_units = min(levels, inventory_units + min(-delta_idx, levels - inventory_units))

        prev_price = price
        raw[i] = float(inventory_units / levels)

    return PaperSignalBuild(
        name="dynamic_grid_2506_11921",
        paper="Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance (arXiv:2506.11921, 2025)",
        family="grid",
        direction_mode="long_only_inventory",
        position=_lag_position(raw),
        metadata={
            "grid_step_pct": float(grid_step),
            "grid_levels": int(levels),
            "reset_inventory_units": int(reset_units),
            "entry_rule": "add inventory when price crosses lower grid levels, reduce when it crosses higher levels",
            "reset_rule": "recenter the grid when price exits the outer band",
            "paper_fidelity": "Core dynamic-grid reset logic is preserved from the public paper description; the open text does not expose every implementation constant, so the grid step is explicit and reproducible here.",
        },
    )


def build_crypto_only_paper_signals(bars: pd.DataFrame, tf: str) -> List[PaperSignalBuild]:
    """Build the legacy single-asset prototype bundle.

    Warning:
        This is a convenience bundle for prior experiments, not an exact
        research-paper replication pack.
    """
    required_cols = {"close", "high", "low"}
    missing = required_cols.difference(bars.columns)
    if missing:
        raise ValueError(f"Bars missing required columns: {sorted(missing)}")

    close = pd.to_numeric(bars["close"], errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(bars["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(bars["low"], errors="coerce").to_numpy(dtype=float)

    if close.size == 0:
        raise ValueError("No bar data provided")

    strategies = [
        _build_dynamic_grid(close, tf=tf),
        _build_adaptive_dual_sma(close, tf=tf),
        _build_rsi_cardwell(close),
        _build_macd(close),
        _build_supertrend(high, low, close),
    ]

    for item in strategies:
        item.position = np.nan_to_num(item.position.astype(float), nan=0.0, posinf=0.0, neginf=0.0)
    return strategies
