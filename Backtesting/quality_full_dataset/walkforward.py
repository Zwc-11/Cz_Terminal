from __future__ import annotations

from typing import Any, Dict, List, Tuple
import math
import numpy as np
from .features import _slice_entry_context
from .quality_search import _apply_causal_risk_overlay, _apply_min_hold, _edge_corr, _enforce_day_trade_floor, _macro_day_bias, _macro_trend_fallback, _optimize_quality_positions, _position_from_params, _trade_count_segments


def _build_walkforward_positions(
    *,
    score: np.ndarray,
    fwd_ret: np.ndarray,
    day_keys: np.ndarray,
    days: List[str],
    ann_factor: float,
    lookback_days: int,
    min_train_days: int,
    min_trades: int,
    max_trades: int,
    size_with_confidence: bool = False,
    quantiles: List[float] | None = None,
    holds: List[int] | None = None,
    entry_context: Dict[str, np.ndarray] | None = None,
    entry_methods: List[str] | None = None,
    asymmetry_profiles: List[Tuple[float, float]] | None = None,
    target_long_share: float = 0.50,
    target_long_shares: List[float] | None = None,
    risk_overlays: List[Dict[str, Any]] | None = None,
    warmup_bootstrap_bars: int = 0,
    min_day_trades: int = 0,
    min_day_trade_coverage: float = 0.90,
    directions: List[float] | None = None,
    optimize_target: str = "balanced",
    bars_per_day: int | None = None,
) -> Dict[str, Any]:
    """Positions day by day. A day is traded with settings fitted on the days before it, or, during
    the warm-up, on its own first bars. ``bars_per_day`` is the length of a full day by the
    calendar; without it the number of rows of the day is used, which is known only afterwards."""
    if score.size != fwd_ret.size or score.size != day_keys.size:
        raise ValueError("score, fwd_ret, and day_keys must have the same length")

    if entry_methods is None:
        entry_methods = ["baseline_score"]
    if asymmetry_profiles is None:
        asymmetry_profiles = [(1.0, 1.0), (0.95, 1.05), (1.05, 0.95)]
    if target_long_shares is None:
        target_long_shares = [float(target_long_share)]
    if risk_overlays is None:
        risk_overlays = [{"name": "none"}]
    if directions is None or len(directions) == 0:
        directions = [1.0, -1.0]
    pos = np.zeros_like(score, dtype=float)
    tuning_logs: List[Dict[str, Any]] = []
    fitted_days = 0
    fallback_days = 0
    warmup_days = 0
    warmup_bootstrap_days = 0
    warmup_skipped_days = 0
    day_trade_floor_hits = 0
    day_trade_floor_misses = 0
    last_params: Dict[str, Any] | None = None
    state_equity = 1.0
    state_peak = 1.0
    recent_day_returns: List[float] = []
    lock_days_remaining = 0
    lock_rearm_required = False
    # The last day that is over. Whatever a day is judged by before it is traded comes from here.
    past_score, past_ret = score[:0], fwd_ret[:0]
    past_ctx = _slice_entry_context(entry_context, np.zeros(score.size, dtype=bool))

    def _estimate_day_return(day_position: np.ndarray, day_returns: np.ndarray) -> float:
        if day_position.size == 0 or day_returns.size == 0:
            return 0.0
        est_log = float(np.sum(day_position * day_returns))
        est_log = float(np.clip(est_log, -0.95, 0.95))
        return float(np.exp(est_log) - 1.0)

    def _risk_mode_for_day() -> Tuple[str, Dict[str, float]]:
        dd = 0.0 if state_peak <= 0 else float(max(0.0, 1.0 - (state_equity / state_peak)))
        runup = float(max(state_peak - 1.0, 0.0))
        recent3 = float(np.sum(recent_day_returns[-3:])) if recent_day_returns else 0.0
        recent5 = float(np.sum(recent_day_returns[-5:])) if recent_day_returns else 0.0

        mode = "normal"
        if lock_days_remaining > 0:
            mode = "lock"
        elif dd >= 0.034 or recent5 <= -0.038 or recent3 <= -0.026:
            mode = "protect"
        return mode, {
            "equity_pre": float(state_equity),
            "peak_pre": float(state_peak),
            "drawdown_pre": float(dd),
            "runup_pre": float(runup),
            "recent3_pre": float(recent3),
            "recent5_pre": float(recent5),
            "lock_days_remaining_pre": int(lock_days_remaining),
            "lock_rearm_required_pre": bool(lock_rearm_required),
        }

    def _effective_min_day_trades(target: int, mode: str) -> int:
        t = int(max(target, 0))
        if t <= 0:
            return 0
        if mode == "protect":
            return int(max(6, math.floor(t * 0.95)))
        if mode == "lock":
            return int(max(5, math.floor(t * 0.85)))
        return t

    def _update_regime_state(day_position: np.ndarray, day_returns: np.ndarray) -> float:
        nonlocal state_equity, state_peak, lock_days_remaining
        est_day_return = _estimate_day_return(day_position, day_returns)
        state_equity = float(max(0.05, state_equity * (1.0 + est_day_return)))
        state_peak = float(max(state_peak, state_equity))
        recent_day_returns.append(float(est_day_return))
        if len(recent_day_returns) > 10:
            del recent_day_returns[:-10]
        if lock_days_remaining > 0:
            lock_days_remaining -= 1
        return float(est_day_return)

    def _params_from_best(best: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "direction": float(best["direction"]),
            "entry_method": str(best["entry_method"]),
            "risk_overlay": best.get("risk_overlay", {"name": "none"}),
            "long_threshold_mult": float(best["long_threshold_mult"]),
            "short_threshold_mult": float(best["short_threshold_mult"]),
            "target_long_share": float(best.get("target_long_share", target_long_share)),
            "quantile": float(best["quantile"]),
            "threshold": float(best["threshold"]),
            "hold_bars": int(best["hold_bars"]),
            "vector_trade_count": int(best["trade_count"]),
            "vector_metrics": best["vector_metrics"],
            "risk_stats": best.get("risk_stats", {}),
            "trade_stats": best.get("trade_stats", {}),
            "entry_quality_proxy": float(best.get("entry_quality_proxy", 0.0)),
            "trend_alignment": float(best.get("trend_alignment", 0.5)),
            "min_day_trade_count": int(best.get("min_day_trade_count", 0)),
            "day_trade_coverage": float(best.get("day_trade_coverage", 0.0)),
            "optimize_target": str(best.get("optimize_target", optimize_target)),
        }

    def _adaptive_target_long_shares(
        ctx: Dict[str, np.ndarray] | None,
        base_shares: List[float],
    ) -> List[float]:
        shares = [float(np.clip(x, 0.25, 0.75)) for x in base_shares]
        if ctx is None:
            return sorted(set(shares))
        if ("trend_long" not in ctx) or ("ret_regime" not in ctx):
            return sorted(set(shares))

        trend_long = ctx["trend_long"]
        ret_regime = ctx["ret_regime"]
        if trend_long.size == 0 or ret_regime.size == 0:
            return sorted(set(shares))

        look = int(min(720, trend_long.size))
        if look <= 0:
            return sorted(set(shares))
        bias = float(np.mean(trend_long[-look:]) + 0.7 * np.mean(ret_regime[-look:]))

        if bias <= -0.00012:
            shares = [x for x in shares if x <= 0.52]
            shares.extend([0.28, 0.34, 0.40, 0.46])
        elif bias <= -0.00006:
            shares = [x for x in shares if x <= 0.55]
            shares.extend([0.34, 0.40, 0.46, 0.50])
        elif bias >= 0.00012:
            shares = [x for x in shares if x >= 0.48]
            shares.extend([0.54, 0.60, 0.66, 0.72])
        elif bias >= 0.00006:
            shares = [x for x in shares if x >= 0.45]
            shares.extend([0.50, 0.54, 0.58, 0.62])
        else:
            shares.extend([0.44, 0.50, 0.56])
        return sorted(set(float(np.clip(x, 0.25, 0.75)) for x in shares))

    for day_idx, day in enumerate(days):
        day_mask = day_keys == day
        if not np.any(day_mask):
            tuning_logs.append({"day": day, "skipped": True, "reason": "no_rows"})
            continue

        day_score = score[day_mask]
        day_ret = fwd_ret[day_mask]
        day_ctx = _slice_entry_context(entry_context, day_mask)
        before = (past_score, past_ret, past_ctx)
        past_score, past_ret, past_ctx = day_score, day_ret, day_ctx
        risk_mode, risk_state_pre = _risk_mode_for_day()
        lock_started_today = False
        if lock_rearm_required and float(risk_state_pre["drawdown_pre"]) <= 0.006:
            lock_rearm_required = False
        if lock_days_remaining <= 0 and (not lock_rearm_required):
            if (
                float(risk_state_pre["runup_pre"]) >= 0.10
                and float(risk_state_pre["drawdown_pre"]) >= 0.03
            ):
                lock_days_remaining = 3
                lock_rearm_required = True
                risk_mode = "lock"
                lock_started_today = True
        risk_state_pre["lock_rearm_required_post_eval"] = bool(lock_rearm_required)
        day_min_trades = _effective_min_day_trades(int(min_day_trades), risk_mode)

        if day_idx < int(min_train_days):
            warmup_days += 1
            bootstrap_bars = int(max(warmup_bootstrap_bars, 0))
            day_length = int(bars_per_day or day_score.size)
            fit_rows = int(min(max(bootstrap_bars, 60), max(day_length - 10, 1)))
            if bootstrap_bars > 0 and day_length > (bootstrap_bars + 10) and int(day_score.size) <= fit_rows:
                tuning_logs.append({"day": day, "skipped": True, "reason": "warmup_day_too_short"})
                continue
            if bootstrap_bars > 0 and day_length > (bootstrap_bars + 10):
                fit_mask = np.arange(int(day_score.size)) < fit_rows
                fit_score = day_score[fit_mask]
                fit_ret = day_ret[fit_mask]
                fit_ctx = _slice_entry_context(day_ctx, fit_mask)
                fit_target_long_shares = _adaptive_target_long_shares(fit_ctx, target_long_shares)
                edge_corr = _edge_corr(fit_score, fit_ret)
                edge_guard = (
                    edge_corr < -0.02
                    and float(risk_state_pre.get("drawdown_pre", 0.0)) > 0.01
                )
                warm_min_trades = max(2, min(8, int(max(2, fit_rows // 60))))
                warm_max_trades = min(
                    int(max_trades),
                    max(warm_min_trades + 4, int(max(30, fit_rows * 0.55))),
                )
                try:
                    best = _optimize_quality_positions(
                        fit_score,
                        fit_ret,
                        ann_factor,
                        min_trades=warm_min_trades,
                        max_trades=warm_max_trades,
                        size_with_confidence=bool(size_with_confidence),
                        quantiles=quantiles,
                        holds=holds,
                        entry_context=fit_ctx,
                        entry_methods=entry_methods,
                        asymmetry_profiles=asymmetry_profiles,
                        target_long_share=float(target_long_share),
                        target_long_shares=fit_target_long_shares,
                        risk_overlays=risk_overlays,
                        min_day_trades=max(0, int(min_day_trades)),
                        min_day_trade_coverage=float(min_day_trade_coverage),
                        directions=directions,
                        optimize_target=str(optimize_target),
                    )
                    params = _params_from_best(best)
                    last_params = params

                    trade_mask = ~fit_mask
                    trade_ctx = _slice_entry_context(day_ctx, trade_mask)
                    macro_bias = _macro_day_bias(fit_ctx)
                    if edge_guard and str(risk_mode).lower() != "lock":
                        macro_pos = _macro_trend_fallback(
                            score=day_score[trade_mask],
                            entry_context=trade_ctx,
                            threshold=float(params["threshold"]),
                            hold_bars=int(params["hold_bars"]),
                            risk_mode=str(risk_mode),
                        )
                        day_pos = np.zeros_like(day_score, dtype=float)
                        day_pos[trade_mask] = _apply_causal_risk_overlay(
                            macro_pos,
                            day_ret[trade_mask],
                            profile={"name": "shock_guard"},
                        )
                        pos[day_mask] = day_pos
                        est_day_return = _update_regime_state(day_pos, day_ret)
                        warmup_bootstrap_days += 1
                        tuning_logs.append(
                            {
                                "day": day,
                                "skipped": False,
                                "reason": "edge_guard_macro_trend",
                                "day_index": int(day_idx),
                                "train_rows": int(fit_rows),
                                "bootstrap_bars": int(bootstrap_bars),
                                "risk_mode": str(risk_mode),
                                "risk_state_pre": risk_state_pre,
                                "edge_corr": float(edge_corr),
                                "estimated_day_return_used_for_state": float(est_day_return),
                                "params": params,
                            }
                        )
                        continue
                    if macro_bias != 0 and edge_corr < 0.01 and str(risk_mode).lower() != "lock":
                        day_pos = np.zeros_like(day_score, dtype=float)
                        macro_pos = np.full(int(day_score[trade_mask].size), float(macro_bias), dtype=float)
                        macro_pos = _apply_min_hold(macro_pos, hold_bars=max(int(params["hold_bars"]), 8))
                        day_pos[trade_mask] = _apply_causal_risk_overlay(
                            macro_pos,
                            day_ret[trade_mask],
                            profile={"name": "shock_guard"},
                        )
                        pos[day_mask] = day_pos
                        est_day_return = _update_regime_state(day_pos, day_ret)
                        warmup_bootstrap_days += 1
                        tuning_logs.append(
                            {
                                "day": day,
                                "skipped": False,
                                "reason": "macro_bias_override",
                                "day_index": int(day_idx),
                                "train_rows": int(fit_rows),
                                "bootstrap_bars": int(bootstrap_bars),
                                "risk_mode": str(risk_mode),
                                "risk_state_pre": risk_state_pre,
                                "edge_corr": float(edge_corr),
                                "macro_bias": int(macro_bias),
                                "estimated_day_return_used_for_state": float(est_day_return),
                                "params": params,
                            }
                        )
                        continue
                    trade_pos = _position_from_params(
                        day_score[trade_mask],
                        direction=float(params["direction"]),
                        threshold=float(params["threshold"]),
                        hold_bars=int(params["hold_bars"]),
                        size_with_confidence=bool(size_with_confidence),
                        entry_context=trade_ctx,
                        entry_method=str(params.get("entry_method", "baseline_score")),
                        long_threshold_mult=float(params.get("long_threshold_mult", 1.0)),
                        short_threshold_mult=float(params.get("short_threshold_mult", 1.0)),
                        risk_mode=str(risk_mode),
                    )
                    trade_pos = _apply_causal_risk_overlay(
                        trade_pos,
                        day_ret[trade_mask],
                        profile=params.get("risk_overlay", {"name": "none"}),
                    )
                    if str(risk_mode).lower() == "protect":
                        trade_pos = _apply_causal_risk_overlay(
                            _macro_trend_fallback(
                                score=day_score[trade_mask],
                                entry_context=trade_ctx,
                                threshold=float(params["threshold"]),
                                hold_bars=int(params["hold_bars"]),
                                risk_mode=str(risk_mode),
                            ),
                            day_ret[trade_mask],
                            profile={"name": "shock_guard"},
                        )
                    floor_info = {
                        "applied": False,
                        "target_min_day_trades": int(day_min_trades),
                        "realized_trades": int(_trade_count_segments(trade_pos)),
                        "floor_met": int(_trade_count_segments(trade_pos)) >= int(day_min_trades),
                    }
                    if int(day_min_trades) > 0:
                        trade_pos, floor_info = _enforce_day_trade_floor(
                            day_score=day_score[trade_mask],
                            day_ret=day_ret[trade_mask],
                            day_ctx=trade_ctx,
                            params=params,
                            size_with_confidence=bool(size_with_confidence),
                            min_day_trades=int(day_min_trades),
                            tune_score=fit_score,
                            tune_ret=fit_ret,
                            tune_ctx=fit_ctx,
                            risk_mode=str(risk_mode),
                        )
                        if bool(floor_info.get("floor_met", False)):
                            day_trade_floor_hits += 1
                        else:
                            day_trade_floor_misses += 1
                    day_pos = np.zeros_like(day_score, dtype=float)
                    day_pos[trade_mask] = trade_pos
                    pos[day_mask] = day_pos
                    est_day_return = _update_regime_state(day_pos, day_ret)

                    warmup_bootstrap_days += 1
                    tuning_logs.append(
                        {
                            "day": day,
                            "skipped": False,
                            "used_fallback": False,
                            "warmup_bootstrap": True,
                            "reason": "warmup_bootstrap_fitted",
                            "day_index": int(day_idx),
                            "train_rows": int(fit_rows),
                            "bootstrap_bars": int(bootstrap_bars),
                            "dynamic_min_trades": int(warm_min_trades),
                            "dynamic_max_trades": int(warm_max_trades),
                            "risk_mode": str(risk_mode),
                            "risk_mode_lock_started_today": bool(lock_started_today),
                            "risk_state_pre": risk_state_pre,
                            "effective_min_day_trades": int(day_min_trades),
                            "estimated_day_return_used_for_state": float(est_day_return),
                            "params": params,
                            "day_trade_floor": floor_info,
                        }
                    )
                    continue
                except ValueError:
                    pass

            if last_params is not None:
                params = dict(last_params)
                edge_corr = _edge_corr(before[0], before[1])
                edge_guard = (
                    edge_corr < -0.02
                    and float(risk_state_pre.get("drawdown_pre", 0.0)) > 0.01
                )
                macro_bias = _macro_day_bias(before[2])
                if edge_guard and str(risk_mode).lower() != "lock":
                    macro_pos = _macro_trend_fallback(
                        score=day_score,
                        entry_context=day_ctx,
                        threshold=float(params["threshold"]),
                        hold_bars=int(params["hold_bars"]),
                        risk_mode=str(risk_mode),
                    )
                    day_pos = _apply_causal_risk_overlay(
                        macro_pos,
                        day_ret,
                        profile={"name": "shock_guard"},
                    )
                    pos[day_mask] = day_pos
                    est_day_return = _update_regime_state(day_pos, day_ret)
                    warmup_bootstrap_days += 1
                    tuning_logs.append(
                        {
                            "day": day,
                            "skipped": False,
                            "reason": "edge_guard_macro_trend",
                            "day_index": int(day_idx),
                            "risk_mode": str(risk_mode),
                            "risk_state_pre": risk_state_pre,
                            "edge_corr": float(edge_corr),
                            "estimated_day_return_used_for_state": float(est_day_return),
                        }
                    )
                    continue
                if macro_bias != 0 and edge_corr < 0.01 and str(risk_mode).lower() != "lock":
                    day_pos = np.full(int(day_score.size), float(macro_bias), dtype=float)
                    day_pos = _apply_min_hold(day_pos, hold_bars=max(int(params["hold_bars"]), 8))
                    day_pos = _apply_causal_risk_overlay(
                        day_pos,
                        day_ret,
                        profile={"name": "shock_guard"},
                    )
                    pos[day_mask] = day_pos
                    est_day_return = _update_regime_state(day_pos, day_ret)
                    warmup_bootstrap_days += 1
                    tuning_logs.append(
                        {
                            "day": day,
                            "skipped": False,
                            "reason": "macro_bias_override",
                            "day_index": int(day_idx),
                            "risk_mode": str(risk_mode),
                            "risk_state_pre": risk_state_pre,
                            "edge_corr": float(edge_corr),
                            "macro_bias": int(macro_bias),
                            "estimated_day_return_used_for_state": float(est_day_return),
                        }
                    )
                    continue
                day_pos = _position_from_params(
                    day_score,
                    direction=float(params["direction"]),
                    threshold=float(params["threshold"]),
                    hold_bars=int(params["hold_bars"]),
                    size_with_confidence=bool(size_with_confidence),
                    entry_context=day_ctx,
                    entry_method=str(params.get("entry_method", "baseline_score")),
                    long_threshold_mult=float(params.get("long_threshold_mult", 1.0)),
                    short_threshold_mult=float(params.get("short_threshold_mult", 1.0)),
                    risk_mode=str(risk_mode),
                )
                day_pos = _apply_causal_risk_overlay(
                    day_pos,
                    day_ret,
                    profile=params.get("risk_overlay", {"name": "none"}),
                )
                if str(risk_mode).lower() == "protect":
                    day_pos = _apply_causal_risk_overlay(
                        _macro_trend_fallback(
                            score=day_score,
                            entry_context=day_ctx,
                            threshold=float(params["threshold"]),
                            hold_bars=int(params["hold_bars"]),
                            risk_mode=str(risk_mode),
                        ),
                        day_ret,
                        profile={"name": "shock_guard"},
                    )
                floor_info = {
                    "applied": False,
                    "target_min_day_trades": int(day_min_trades),
                    "realized_trades": int(_trade_count_segments(day_pos)),
                    "floor_met": int(_trade_count_segments(day_pos)) >= int(day_min_trades),
                }
                if int(day_min_trades) > 0:
                    day_pos, floor_info = _enforce_day_trade_floor(
                        day_score=day_score,
                        day_ret=day_ret,
                        day_ctx=day_ctx,
                        params=params,
                        size_with_confidence=bool(size_with_confidence),
                        min_day_trades=int(day_min_trades),
                        tune_score=before[0],
                        tune_ret=before[1],
                        tune_ctx=before[2],
                        risk_mode=str(risk_mode),
                    )
                    if bool(floor_info.get("floor_met", False)):
                        day_trade_floor_hits += 1
                    else:
                        day_trade_floor_misses += 1
                pos[day_mask] = day_pos
                est_day_return = _update_regime_state(day_pos, day_ret)
                warmup_bootstrap_days += 1
                tuning_logs.append(
                    {
                        "day": day,
                        "skipped": False,
                        "used_fallback": True,
                        "warmup_bootstrap": True,
                        "reason": "warmup_reuse_last_params",
                        "day_index": int(day_idx),
                        "train_rows": 0,
                        "bootstrap_bars": int(bootstrap_bars),
                        "risk_mode": str(risk_mode),
                        "risk_mode_lock_started_today": bool(lock_started_today),
                        "risk_state_pre": risk_state_pre,
                        "effective_min_day_trades": int(day_min_trades),
                        "estimated_day_return_used_for_state": float(est_day_return),
                        "params": params,
                        "day_trade_floor": floor_info,
                    }
                )
                continue

            warmup_skipped_days += 1
            tuning_logs.append(
                {
                    "day": day,
                    "skipped": True,
                    "reason": "warmup",
                    "day_index": int(day_idx),
                    "day_rows": int(day_score.size),
                    "warmup_bootstrap_attempted": bool(bootstrap_bars > 0),
                    "warmup_bootstrap_bars": int(bootstrap_bars),
                }
            )
            continue

        train_start = max(0, day_idx - int(lookback_days))
        train_days = days[train_start:day_idx]
        train_mask = np.isin(day_keys, train_days)

        train_score = score[train_mask]
        train_ret = fwd_ret[train_mask]
        train_ctx = _slice_entry_context(entry_context, train_mask)
        train_target_long_shares = _adaptive_target_long_shares(train_ctx, target_long_shares)
        train_rows = int(train_score.size)
        edge_corr = _edge_corr(train_score, train_ret)
        edge_guard = (
            edge_corr < -0.02
            and (
                float(risk_state_pre.get("drawdown_pre", 0.0)) > 0.01
                or float(risk_state_pre.get("recent5_pre", 0.0)) < -0.01
            )
        )
        macro_bias = _macro_day_bias(before[2])

        _, train_counts = np.unique(day_keys[train_mask], return_counts=True)
        dynamic_min_floor = int(np.clip(round(0.12 * float(np.median(train_counts))), 4, 25)) if train_rows else 4
        dynamic_min_trades = max(
            int(dynamic_min_floor),
            min(
                int(min_trades),
                int(max(dynamic_min_floor, train_rows // 180)),
            ),
        )
        dynamic_max_trades = min(int(max_trades), max(dynamic_min_trades + 10, int(train_rows * 0.70)))

        used_fallback = False
        try:
            best = _optimize_quality_positions(
                train_score,
                train_ret,
                ann_factor,
                min_trades=dynamic_min_trades,
                max_trades=dynamic_max_trades,
                size_with_confidence=bool(size_with_confidence),
                quantiles=quantiles,
                holds=holds,
                entry_context=train_ctx,
                entry_methods=entry_methods,
                asymmetry_profiles=asymmetry_profiles,
                target_long_share=float(target_long_share),
                target_long_shares=train_target_long_shares,
                risk_overlays=risk_overlays,
                day_keys=day_keys[train_mask],
                min_day_trades=max(0, int(min_day_trades)),
                min_day_trade_coverage=float(min_day_trade_coverage),
                directions=directions,
                optimize_target=str(optimize_target),
            )
            params = _params_from_best(best)
            last_params = params
            fitted_days += 1
        except ValueError:
            if last_params is None:
                tuning_logs.append(
                    {
                        "day": day,
                        "skipped": True,
                        "reason": "insufficient_train_signal",
                        "train_rows": train_rows,
                    }
                )
                continue
            used_fallback = True
            fallback_days += 1
            params = dict(last_params)

        day_pos = _position_from_params(
            day_score,
            direction=float(params["direction"]),
            threshold=float(params["threshold"]),
            hold_bars=int(params["hold_bars"]),
            size_with_confidence=bool(size_with_confidence),
            entry_context=day_ctx,
            entry_method=str(params.get("entry_method", "baseline_score")),
            long_threshold_mult=float(params.get("long_threshold_mult", 1.0)),
            short_threshold_mult=float(params.get("short_threshold_mult", 1.0)),
            risk_mode=str(risk_mode),
        )
        day_pos = _apply_causal_risk_overlay(
            day_pos,
            day_ret,
            profile=params.get("risk_overlay", {"name": "none"}),
        )
        if str(risk_mode).lower() == "protect":
            day_pos = _apply_causal_risk_overlay(
                _macro_trend_fallback(
                    score=day_score,
                    entry_context=day_ctx,
                    threshold=float(params["threshold"]),
                    hold_bars=int(params["hold_bars"]),
                    risk_mode=str(risk_mode),
                ),
                day_ret,
                profile={"name": "shock_guard"},
            )
        if macro_bias != 0 and edge_corr < 0.01 and str(risk_mode).lower() != "lock":
            day_pos = _apply_causal_risk_overlay(
                _apply_min_hold(
                    np.full(int(day_score.size), float(macro_bias), dtype=float),
                    hold_bars=max(int(params["hold_bars"]), 8),
                ),
                day_ret,
                profile={"name": "shock_guard"},
            )
        if edge_guard and str(risk_mode).lower() != "lock":
            day_pos = _apply_causal_risk_overlay(
                _macro_trend_fallback(
                    score=day_score,
                    entry_context=day_ctx,
                    threshold=float(params["threshold"]),
                    hold_bars=int(params["hold_bars"]),
                    risk_mode=str(risk_mode),
                ),
                day_ret,
                profile={"name": "shock_guard"},
            )
            floor_info = {
                "applied": False,
                "target_min_day_trades": int(day_min_trades),
                "realized_trades": int(_trade_count_segments(day_pos)),
                "floor_met": bool(int(_trade_count_segments(day_pos)) >= int(day_min_trades)),
                "reason": "edge_guard_macro_trend",
                "edge_corr": float(edge_corr),
            }
        floor_info = {
            "applied": False,
            "target_min_day_trades": int(day_min_trades),
            "realized_trades": int(_trade_count_segments(day_pos)),
            "floor_met": int(_trade_count_segments(day_pos)) >= int(day_min_trades),
        }
        if int(day_min_trades) > 0:
            day_pos, floor_info = _enforce_day_trade_floor(
                day_score=day_score,
                day_ret=day_ret,
                day_ctx=day_ctx,
                params=params,
                size_with_confidence=bool(size_with_confidence),
                min_day_trades=int(day_min_trades),
                tune_score=before[0],
                tune_ret=before[1],
                tune_ctx=before[2],
                risk_mode=str(risk_mode),
            )
            if bool(floor_info.get("floor_met", False)):
                day_trade_floor_hits += 1
            else:
                day_trade_floor_misses += 1
        pos[day_mask] = day_pos
        est_day_return = _update_regime_state(day_pos, day_ret)

        tuning_logs.append(
            {
                "day": day,
                "skipped": False,
                "used_fallback": bool(used_fallback),
                "train_start_day": str(train_days[0]) if train_days else None,
                "train_end_day": str(train_days[-1]) if train_days else None,
                "train_days": int(len(train_days)),
                "train_rows": train_rows,
                "dynamic_min_trades": int(dynamic_min_trades),
                "dynamic_max_trades": int(dynamic_max_trades),
                "risk_mode": str(risk_mode),
                "risk_mode_lock_started_today": bool(lock_started_today),
                "risk_state_pre": risk_state_pre,
                "effective_min_day_trades": int(day_min_trades),
                "estimated_day_return_used_for_state": float(est_day_return),
                "params": params,
                "day_trade_floor": floor_info,
            }
        )

    return {
        "position": pos,
        "tuning_logs": tuning_logs,
        "meta": {
            "lookback_days": int(lookback_days),
            "min_train_days": int(min_train_days),
            "fitted_days": int(fitted_days),
            "fallback_days": int(fallback_days),
            "warmup_days": int(warmup_days),
            "warmup_bootstrap_bars": int(max(warmup_bootstrap_bars, 0)),
            "warmup_bootstrap_days": int(warmup_bootstrap_days),
            "warmup_skipped_days": int(warmup_skipped_days),
            "min_day_trades_target": int(max(min_day_trades, 0)),
            "min_day_trade_coverage": float(min_day_trade_coverage),
            "day_trade_floor_hits": int(day_trade_floor_hits),
            "day_trade_floor_misses": int(day_trade_floor_misses),
        },
    }
