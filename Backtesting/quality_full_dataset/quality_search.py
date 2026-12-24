from __future__ import annotations

from typing import Any, Dict, List, Tuple
import numpy as np
from .features import _entry_trend_alignment, _slice_entry_context



def _position_from_params(*args, **kwargs):
    from .positioning import _position_from_params as _impl

    return _impl(*args, **kwargs)
def _apply_min_hold(raw_signal: np.ndarray, hold_bars: int) -> np.ndarray:
    hold = max(int(hold_bars), 1)
    out = np.zeros_like(raw_signal, dtype=float)
    last = 0.0
    last_change = -10**9
    for i, sig in enumerate(raw_signal):
        s = float(sig)
        if s != last and (i - last_change) >= hold:
            last = s
            last_change = i
        out[i] = last
    return out


def _trade_count(position: np.ndarray) -> int:
    return int(np.sum(np.abs(np.diff(position, prepend=0.0)) > 1e-9))


def _trade_count_segments(position: np.ndarray) -> int:
    sig = np.sign(position)
    if sig.size == 0:
        return 0
    trades = 0
    curr = 0.0
    for s in sig:
        side = float(s)
        if abs(side) < 1e-12:
            if abs(curr) > 0.0:
                trades += 1
                curr = 0.0
            continue
        if abs(curr) < 1e-12:
            curr = side
            continue
        if side != curr:
            trades += 1
            curr = side
    if abs(curr) > 0.0:
        trades += 1
    return int(trades)


def _edge_corr(score: np.ndarray, fwd_ret: np.ndarray) -> float:
    if score.size == 0 or fwd_ret.size == 0 or score.size != fwd_ret.size:
        return 0.0
    if score.size < 120:
        return 0.0
    s = score.astype(float)
    r = fwd_ret.astype(float)
    s_std = float(np.std(s))
    r_std = float(np.std(r))
    if s_std < 1e-12 or r_std < 1e-12:
        return 0.0
    return float(np.corrcoef(s, r)[0, 1])


def _macro_trend_fallback(
    *,
    score: np.ndarray,
    entry_context: Dict[str, np.ndarray] | None,
    threshold: float,
    hold_bars: int,
    risk_mode: str,
) -> np.ndarray:
    if entry_context is None:
        return _position_from_params(
            score,
            direction=1.0,
            threshold=float(threshold) * 0.85,
            hold_bars=max(int(hold_bars), 8),
            size_with_confidence=True,
            entry_context=entry_context,
            entry_method="paper_macro_trend_follow",
            long_threshold_mult=1.0,
            short_threshold_mult=1.0,
            risk_mode=str(risk_mode),
        )
    required = ["trend_persistence_96", "trend_macro", "adx14"]
    if any(k not in entry_context for k in required):
        return _position_from_params(
            score,
            direction=1.0,
            threshold=float(threshold) * 0.85,
            hold_bars=max(int(hold_bars), 8),
            size_with_confidence=True,
            entry_context=entry_context,
            entry_method="paper_macro_trend_follow",
            long_threshold_mult=1.0,
            short_threshold_mult=1.0,
            risk_mode=str(risk_mode),
        )
    p96 = entry_context["trend_persistence_96"]
    tmacro = entry_context["trend_macro"]
    adx = entry_context["adx14"]
    macro_up = (p96 > 0.06) & (tmacro > 0.0) & (adx > 18.0)
    macro_dn = (p96 < -0.06) & (tmacro < 0.0) & (adx > 18.0)
    raw = np.where(macro_up, 1.0, np.where(macro_dn, -1.0, 0.0)).astype(float)
    held = _apply_min_hold(raw, hold_bars=max(int(hold_bars), 8))
    return held.astype(float)


def _macro_day_bias(day_ctx: Dict[str, np.ndarray] | None) -> int:
    """Which way the trend pointed over the given bars: 1, -1 or 0.

    It averages over all of them, so it is known only once the last one has closed. To trade a
    day, pass the day before.
    """
    if day_ctx is None:
        return 0
    required = ["trend_persistence_96", "trend_macro", "adx14"]
    if any(k not in day_ctx for k in required):
        return 0
    p96 = day_ctx["trend_persistence_96"]
    tmacro = day_ctx["trend_macro"]
    adx = day_ctx["adx14"]
    if p96.size == 0:
        return 0
    macro_up = (p96 > 0.04) & (tmacro > 0.0) & (adx > 16.0)
    macro_dn = (p96 < -0.04) & (tmacro < 0.0) & (adx > 16.0)
    up_share = float(np.mean(macro_up))
    dn_share = float(np.mean(macro_dn))
    if up_share > 0.60 and up_share >= dn_share:
        return 1
    if dn_share > 0.60 and dn_share > up_share:
        return -1
    trend_score = float(np.mean(p96) + (8.0 * np.mean(tmacro)))
    if trend_score > 0.025:
        return 1
    if trend_score < -0.025:
        return -1
    return 0


def _apply_macro_bias_postfilter(
    *,
    position: np.ndarray,
    day_keys: np.ndarray,
    entry_context: Dict[str, np.ndarray] | None,
    bar_interval: str,
    score_kind: str,
) -> np.ndarray:
    tf = str(bar_interval).strip().lower()
    if score_kind not in {"micro", "nn", "micro_v2", "nn_v2"}:
        return position.astype(float)
    # Disable aggressive daily macro-side override on 5m to preserve range alpha.
    if tf not in {"1m", "15m"}:
        return position.astype(float)
    if entry_context is None or day_keys.size != position.size:
        return position.astype(float)
    hold_bars_by_tf = {
        "1m": 90,
        "15m": 10,
    }
    hold_bars = int(hold_bars_by_tf.get(tf, 16))
    out = position.astype(float).copy()
    days = np.unique(day_keys)
    for before, d in zip(days[:-1], days[1:]):
        mask = day_keys == d
        bias = _macro_day_bias(_slice_entry_context(entry_context, day_keys == before))
        if bias == 0:
            continue
        # With the trend from the start of the day; once a signal agrees with it, only while one does.
        # (Whether any signal of the day will agree is not known in the morning.)
        agrees = out[mask] * bias > 0.0
        seen = np.logical_or.accumulate(agrees)
        day_pos = np.where(agrees | ~seen, float(bias), 0.0)
        day_pos = _apply_min_hold(day_pos, hold_bars=hold_bars)
        out[mask] = day_pos
    return out


def _entry_quality_proxy(
    *,
    score: np.ndarray,
    position: np.ndarray,
    direction: float,
    entry_context: Dict[str, np.ndarray] | None = None,
) -> float:
    if score.size == 0 or position.size == 0:
        return 0.0
    side = np.sign(position)
    prev = np.concatenate(([0.0], side[:-1]))
    entry_mask = (side != 0.0) & (side != prev)
    if not np.any(entry_mask):
        return 0.0
    score_dir = score * float(direction)
    edge = np.abs(score_dir[entry_mask])
    align = float(np.mean(np.sign(score_dir[entry_mask]) == side[entry_mask]))
    trend_align = _entry_trend_alignment(position=position, entry_context=entry_context)
    chase_penalty = 0.0
    stress_penalty = 0.0
    if entry_context is not None:
        mom3 = entry_context.get("mom_3")
        vol_z = entry_context.get("vol_z")
        vol_ratio = entry_context.get("vol_ratio_15_90")
        ret_1 = entry_context.get("ret_1")
        if (
            mom3 is not None
            and vol_z is not None
            and vol_ratio is not None
            and ret_1 is not None
            and mom3.size == position.size
        ):
            e_side = side[entry_mask]
            e_mom3 = mom3[entry_mask]
            e_volz = vol_z[entry_mask]
            e_volr = vol_ratio[entry_mask]
            e_ret1 = ret_1[entry_mask]
            side_mom = e_side * e_mom3
            chase_thr = 0.0014 + 0.00045 * np.maximum(e_volz, 0.0)
            chase_penalty = float(np.mean(np.maximum(side_mom - chase_thr, 0.0)))
            stress_penalty = float(
                np.mean(
                    np.maximum(e_volz - 1.35, 0.0)
                    + 0.55 * np.maximum(e_volr - 1.35, 0.0)
                    + 70.0 * np.maximum(np.abs(e_ret1) - 0.0016, 0.0)
                )
            )
    quality = (
        float(np.mean(edge))
        + 0.25 * float(np.median(edge))
        + 0.10 * align
        + 0.12 * float(trend_align)
        - 0.03 * chase_penalty
        - 0.01 * stress_penalty
    )
    return quality


def _enforce_day_trade_floor(
    *,
    day_score: np.ndarray,
    day_ret: np.ndarray,
    day_ctx: Dict[str, np.ndarray] | None,
    params: Dict[str, Any],
    size_with_confidence: bool,
    min_day_trades: int,
    tune_score: np.ndarray,
    tune_ret: np.ndarray,
    tune_ctx: Dict[str, np.ndarray] | None,
    risk_mode: str = "normal",
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Loosen the entry rule until it would have traded often enough, then trade the day with it.

    How often a setting trades can only be known afterwards, so settings are compared on
    ``tune_*``, bars that had closed before the day began. The day itself then gets one setting,
    and may still end with fewer trades than wanted.
    """
    target = int(max(min_day_trades, 0))
    if target <= 0:
        base = _position_from_params(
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
        base = _apply_causal_risk_overlay(
            base,
            day_ret,
            profile=params.get("risk_overlay", {"name": "none"}),
        )
        return base, {"applied": False, "target_min_day_trades": 0, "realized_trades": _trade_count_segments(base)}

    direction = float(params["direction"])
    base_method = str(params.get("entry_method", "baseline_score"))
    base_threshold = float(params["threshold"])
    base_hold = int(params["hold_bars"])
    long_mult = float(params.get("long_threshold_mult", 1.0))
    short_mult = float(params.get("short_threshold_mult", 1.0))
    base_profile = params.get("risk_overlay", {"name": "none"})
    mode = str(risk_mode).lower()

    method_candidates = [base_method]
    if base_method != "baseline_score":
        method_candidates.append("baseline_score")
    hold_candidates = []
    for h in [base_hold, min(base_hold, 3), 2, 1]:
        hi = int(max(h, 1))
        if hi not in hold_candidates:
            hold_candidates.append(hi)
    threshold_scales = [1.00, 0.92, 0.84, 0.76, 0.68, 0.60]

    def _run_candidate(
        entry_method: str,
        hold_bars: int,
        thr_scale: float,
        profile: Dict[str, Any],
        run_score: np.ndarray = tune_score,
        run_ret: np.ndarray = tune_ret,
        run_ctx: Dict[str, np.ndarray] | None = tune_ctx,
    ) -> Dict[str, Any]:
        thr = float(max(base_threshold * float(thr_scale), 0.0))
        p = _position_from_params(
            run_score,
            direction=direction,
            threshold=thr,
            hold_bars=int(hold_bars),
            size_with_confidence=bool(size_with_confidence),
            entry_context=run_ctx,
            entry_method=str(entry_method),
            long_threshold_mult=long_mult,
            short_threshold_mult=short_mult,
            risk_mode=str(risk_mode),
        )
        p = _apply_causal_risk_overlay(p, run_ret, profile=profile)
        trades = _trade_count_segments(p)
        quality = _entry_quality_proxy(
            score=run_score,
            position=p,
            direction=direction,
            entry_context=run_ctx,
        )
        return {
            "position": p,
            "entry_method": str(entry_method),
            "hold_bars": int(hold_bars),
            "threshold": float(thr),
            "threshold_scale": float(thr_scale),
            "trades": int(trades),
            "quality": float(quality),
            "risk_overlay": dict(profile),
        }

    best_hit: Dict[str, Any] | None = None
    best_fallback: Dict[str, Any] | None = None

    profile_candidates = [base_profile]
    if str(base_profile.get("name", "none")) != "none":
        profile_candidates.append({"name": "none"})

    for profile in profile_candidates:
        for m in method_candidates:
            for h in hold_candidates:
                for sc in threshold_scales:
                    cand = _run_candidate(m, h, sc, profile)
                    if best_fallback is None:
                        best_fallback = cand
                    else:
                        fb_rank = (int(best_fallback["trades"]), float(best_fallback["quality"]))
                        c_rank = (int(cand["trades"]), float(cand["quality"]))
                        if c_rank > fb_rank:
                            best_fallback = cand

                    if int(cand["trades"]) >= target:
                        obj = float(cand["quality"]) - 0.004 * float(max(int(cand["trades"]) - target, 0))
                        cand["objective"] = float(obj)
                        if best_hit is None or float(cand["objective"]) > float(best_hit["objective"]):
                            best_hit = cand

    baseline = _run_candidate(base_method, base_hold, 1.0, base_profile)
    chosen = best_hit if best_hit is not None else best_fallback
    if chosen is None or tune_score.size == 0:
        chosen = baseline

    def _trade_the_day(setting: Dict[str, Any]) -> Tuple[np.ndarray, int]:
        run = _run_candidate(
            setting["entry_method"],
            setting["hold_bars"],
            setting["threshold_scale"],
            setting["risk_overlay"],
            day_score,
            day_ret,
            day_ctx,
        )
        return run["position"], int(run["trades"])

    if mode in {"protect", "lock"}:
        position, realized = _trade_the_day(baseline)
        return position, {
            "applied": False,
            "target_min_day_trades": int(target),
            "realized_trades": realized,
            "floor_met": bool(realized >= target),
            "reason": "risk_mode_floor_relaxed",
            "selected_entry_method": str(baseline["entry_method"]),
            "selected_hold_bars": int(baseline["hold_bars"]),
            "selected_threshold": float(baseline["threshold"]),
            "selected_threshold_scale": float(baseline["threshold_scale"]),
            "selected_risk_overlay": str(baseline["risk_overlay"].get("name", "none")),
            "selected_quality_proxy": float(baseline["quality"]),
            "baseline_trades": int(baseline["trades"]),
            "baseline_quality_proxy": float(baseline["quality"]),
        }

    changed = (
        str(chosen["entry_method"]) != str(baseline["entry_method"])
        or int(chosen["hold_bars"]) != int(baseline["hold_bars"])
        or abs(float(chosen["threshold"]) - float(baseline["threshold"])) > 1e-12
        or str(chosen["risk_overlay"].get("name", "none")) != str(baseline["risk_overlay"].get("name", "none"))
    )
    position, realized = _trade_the_day(chosen)
    return position, {
        "applied": bool(changed),
        "target_min_day_trades": int(target),
        "realized_trades": realized,
        "floor_met": bool(realized >= target),
        "selected_entry_method": str(chosen["entry_method"]),
        "selected_hold_bars": int(chosen["hold_bars"]),
        "selected_threshold": float(chosen["threshold"]),
        "selected_threshold_scale": float(chosen["threshold_scale"]),
        "selected_risk_overlay": str(chosen["risk_overlay"].get("name", "none")),
        "selected_quality_proxy": float(chosen["quality"]),
        "baseline_trades": int(baseline["trades"]),
        "baseline_quality_proxy": float(baseline["quality"]),
    }


def _trade_stats_from_position(position: np.ndarray, fwd_ret: np.ndarray) -> Dict[str, float]:
    if position.size != fwd_ret.size:
        raise ValueError("position and fwd_ret must have same length")

    trade_sides: List[float] = []
    trade_pnls: List[float] = []
    curr_side = 0.0
    curr_pnl = 0.0
    for expo, ret in zip(position, fwd_ret):
        side = float(np.sign(expo))
        pnl = float(expo * ret)
        if abs(side) < 1e-12:
            if abs(curr_side) > 0.0:
                trade_sides.append(curr_side)
                trade_pnls.append(curr_pnl)
                curr_side = 0.0
                curr_pnl = 0.0
            continue
        if abs(curr_side) < 1e-12:
            curr_side = side
            curr_pnl = pnl
            continue
        if side == curr_side:
            curr_pnl += pnl
            continue
        trade_sides.append(curr_side)
        trade_pnls.append(curr_pnl)
        curr_side = side
        curr_pnl = pnl

    if abs(curr_side) > 0.0:
        trade_sides.append(curr_side)
        trade_pnls.append(curr_pnl)

    if not trade_pnls:
        return {
            "trade_count": 0,
            "long_count": 0,
            "short_count": 0,
            "long_share": 0.5,
            "overall_win_rate": 0.0,
            "long_win_rate": 0.0,
            "short_win_rate": 0.0,
            "avg_win": 0.0,
            "avg_loss": 0.0,
            "win_loss_ratio": 0.0,
        }

    sides = np.asarray(trade_sides, dtype=float)
    pnls = np.asarray(trade_pnls, dtype=float)
    long_mask = sides > 0.0
    short_mask = sides < 0.0
    long_pnl = pnls[long_mask]
    short_pnl = pnls[short_mask]

    def _win_rate(x: np.ndarray) -> float:
        if x.size == 0:
            return 0.0
        return float(np.mean(x > 0.0))

    wins = pnls[pnls > 0.0]
    losses = pnls[pnls < 0.0]
    avg_win = float(np.mean(wins)) if wins.size else 0.0
    avg_loss = float(np.mean(losses)) if losses.size else 0.0
    win_loss_ratio = float(avg_win / abs(avg_loss)) if avg_loss < 0 else 0.0

    total = int(pnls.size)
    long_count = int(long_pnl.size)
    short_count = int(short_pnl.size)
    return {
        "trade_count": total,
        "long_count": long_count,
        "short_count": short_count,
        "long_share": float((long_count / total) if total else 0.5),
        "overall_win_rate": float(np.mean(pnls > 0.0)),
        "long_win_rate": _win_rate(long_pnl),
        "short_win_rate": _win_rate(short_pnl),
        "avg_win": avg_win,
        "avg_loss": avg_loss,
        "win_loss_ratio": win_loss_ratio,
    }


def _vector_metrics(position: np.ndarray, fwd_ret: np.ndarray, ann_factor: float) -> Dict[str, float]:
    pnl = position * fwd_ret
    mu = float(np.mean(pnl))
    sigma = float(np.std(pnl))
    sharpe = 0.0 if sigma < 1e-12 else float((mu / sigma) * ann_factor)
    cum = np.cumsum(pnl)
    equity = np.exp(cum)
    running_max = np.maximum.accumulate(equity)
    drawdown = np.where(running_max > 0, (equity - running_max) / running_max, 0.0)
    gross_win = float(np.sum(pnl[pnl > 0]))
    gross_loss = float(-np.sum(pnl[pnl < 0]))
    return {
        "sharpe": sharpe,
        "total_return": float(np.exp(float(np.sum(pnl))) - 1.0),
        "max_drawdown": float(np.min(drawdown)) if drawdown.size else 0.0,
        "profit_factor": float(gross_win / gross_loss) if gross_loss > 1e-12 else 0.0,
    }


def _vector_risk_stats(position: np.ndarray, fwd_ret: np.ndarray, ann_factor: float) -> Dict[str, float]:
    pnl = position * fwd_ret
    mu = float(np.mean(pnl))
    downside = pnl[pnl < 0.0]
    downside_std = float(np.std(downside)) if downside.size else 0.0
    sortino = 0.0 if downside_std < 1e-12 else float((mu / downside_std) * ann_factor)

    total_return = float(np.exp(float(np.sum(pnl))) - 1.0)
    cum = np.cumsum(pnl)
    equity = np.exp(cum)
    if equity.size > 0:
        run_max = np.maximum.accumulate(equity)
        draw = np.where(run_max > 0, (equity - run_max) / run_max, 0.0)
        max_drawdown = float(np.min(draw))
    else:
        max_drawdown = 0.0
    calmar = 0.0 if max_drawdown >= 0.0 else float(total_return / abs(max_drawdown))

    tail_q05 = float(np.quantile(pnl, 0.05)) if pnl.size > 10 else 0.0
    sigma = float(np.std(pnl))
    skew = 0.0
    if sigma > 1e-12:
        centered = pnl - mu
        skew = float(np.mean((centered / sigma) ** 3))

    return {
        "sortino": sortino,
        "calmar": calmar,
        "tail_q05": tail_q05,
        "skew": skew,
    }


def _apply_causal_risk_overlay(
    position: np.ndarray,
    fwd_ret: np.ndarray,
    *,
    profile: Dict[str, Any] | None = None,
) -> np.ndarray:
    if profile is None:
        return position.astype(float)

    if str(profile.get("name", "none")) == "none":
        return position.astype(float)

    out = np.zeros_like(position, dtype=float)
    n = int(position.size)
    if n == 0:
        return out

    vol_target = float(profile.get("vol_target", 0.0))
    vol_lookback = int(profile.get("vol_lookback", 60))
    max_scale = float(profile.get("max_scale", 1.0))
    dd_soft = float(profile.get("dd_soft", 0.10))
    dd_hard = float(profile.get("dd_hard", 0.18))
    dd_throttle = float(profile.get("dd_throttle", 0.60))
    restart_buffer = float(profile.get("restart_buffer", 0.025))
    loss_streak_limit = int(profile.get("loss_streak_limit", 3))
    loss_streak_scale = float(profile.get("loss_streak_scale", 0.60))

    equity = 1.0
    peak = 1.0
    recent_realized: List[float] = []
    loss_streak = 0

    for i in range(n):
        if i > 0:
            realized_prev = float(out[i - 1] * fwd_ret[i - 1])
            equity *= float(np.exp(realized_prev))
            peak = max(peak, equity)
            if realized_prev < 0.0:
                loss_streak += 1
            else:
                loss_streak = 0
            recent_realized.append(realized_prev)
            if len(recent_realized) > vol_lookback:
                recent_realized.pop(0)

        dd = 0.0 if peak <= 0.0 else float((equity - peak) / peak)
        dd_mag = -min(dd, 0.0)
        dd_factor = 1.0
        if dd_mag >= dd_hard:
            dd_factor = 0.0
        elif dd_mag >= dd_soft:
            span = max(dd_hard - dd_soft, 1e-9)
            frac = float((dd_mag - dd_soft) / span)
            dd_factor = max(0.0, float(dd_throttle) * (1.0 - frac))
        elif dd_mag <= max(dd_soft - restart_buffer, 0.0):
            dd_factor = 1.0

        vol_factor = 1.0
        if vol_target > 0.0 and len(recent_realized) >= max(10, vol_lookback // 3):
            sigma = float(np.std(np.asarray(recent_realized, dtype=float)))
            if sigma > 1e-12:
                vol_factor = min(float(max_scale), float(vol_target / sigma))

        streak_factor = float(loss_streak_scale) if loss_streak >= loss_streak_limit else 1.0
        scale = float(np.clip(vol_factor * dd_factor * streak_factor, 0.0, max_scale))
        out[i] = float(position[i]) * scale

    return out


def _optimize_quality_positions(
    score: np.ndarray,
    fwd_ret: np.ndarray,
    ann_factor: float,
    *,
    min_trades: int = 120,
    max_trades: int = 9000,
    size_with_confidence: bool = False,
    quantiles: List[float] | None = None,
    holds: List[int] | None = None,
    entry_context: Dict[str, np.ndarray] | None = None,
    entry_methods: List[str] | None = None,
    asymmetry_profiles: List[Tuple[float, float]] | None = None,
    target_long_share: float = 0.50,
    target_long_shares: List[float] | None = None,
    risk_overlays: List[Dict[str, Any]] | None = None,
    day_keys: np.ndarray | None = None,
    min_day_trades: int = 0,
    min_day_trade_coverage: float = 0.90,
    directions: List[float] | None = None,
    optimize_target: str = "balanced",
) -> Dict[str, Any]:
    if quantiles is None:
        quantiles = [0.65, 0.70, 0.75, 0.80, 0.85, 0.90, 0.93, 0.95]
    if holds is None:
        holds = [3, 5, 8, 10, 12, 15, 20, 30, 40]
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

    abs_score = np.abs(score)
    best: Dict[str, Any] | None = None
    day_slices: List[Tuple[int, int]] = []
    if day_keys is not None:
        if day_keys.size != score.size:
            raise ValueError("day_keys must match score length when provided")
        start = 0
        for i in range(1, int(day_keys.size)):
            if day_keys[i] != day_keys[i - 1]:
                day_slices.append((start, i))
                start = i
        day_slices.append((start, int(day_keys.size)))

    for direction in directions:
        for entry_method in entry_methods:
            for q in quantiles:
                threshold = float(np.quantile(abs_score, q))
                for hold in holds:
                    for long_mult, short_mult in asymmetry_profiles:
                        pos = _position_from_params(
                            score,
                            direction=float(direction),
                            threshold=float(threshold),
                            hold_bars=int(hold),
                            size_with_confidence=bool(size_with_confidence),
                            entry_context=entry_context,
                            entry_method=str(entry_method),
                            long_threshold_mult=float(long_mult),
                            short_threshold_mult=float(short_mult),
                        )
                        for overlay in risk_overlays:
                            pos_overlay = _apply_causal_risk_overlay(pos, fwd_ret, profile=overlay)
                            trade_stats = _trade_stats_from_position(pos_overlay, fwd_ret)
                            trades = int(trade_stats["trade_count"])
                            if trades < min_trades or trades > max_trades:
                                continue
                            metrics = _vector_metrics(pos_overlay, fwd_ret, ann_factor)
                            risk_stats = _vector_risk_stats(pos_overlay, fwd_ret, ann_factor)
                            entry_quality = _entry_quality_proxy(
                                score=score,
                                position=pos_overlay,
                                direction=float(direction),
                                entry_context=entry_context,
                            )
                            trend_alignment = _entry_trend_alignment(
                                position=pos_overlay,
                                entry_context=entry_context,
                            )

                            min_day_realized = 0
                            day_trade_coverage = 1.0
                            if int(min_day_trades) > 0 and day_slices:
                                counts = [_trade_count_segments(pos_overlay[s:e]) for s, e in day_slices]
                                min_day_realized = int(min(counts)) if counts else 0
                                day_trade_coverage = (
                                    float(np.mean(np.asarray(counts, dtype=float) >= float(min_day_trades)))
                                    if counts
                                    else 0.0
                                )
                                if day_trade_coverage < float(min_day_trade_coverage):
                                    continue

                            long_count = int(trade_stats["long_count"])
                            short_count = int(trade_stats["short_count"])
                            long_wr = float(trade_stats["long_win_rate"]) if long_count > 0 else 0.50
                            short_wr = float(trade_stats["short_win_rate"]) if short_count > 0 else 0.50
                            side_quality = min(long_wr, short_wr)
                            win_loss_ratio = float(min(trade_stats["win_loss_ratio"], 3.0))
                            tail_penalty = max(-float(risk_stats["tail_q05"]), 0.0)

                            for target_ls in target_long_shares:
                                side_balance = 1.0 - abs(float(trade_stats["long_share"]) - float(target_ls))
                                side_coverage = (
                                    float(min(long_count, short_count)) / float(max(trades, 1))
                                    if trades > 0
                                    else 0.0
                                )
                                if str(optimize_target).lower() == "profit":
                                    # Profit-first objective (still regularized to avoid pathological tails).
                                    objective = (
                                        (4.20 * metrics["total_return"])
                                        + (0.34 * max(metrics["profit_factor"] - 1.0, -0.7))
                                        + (0.12 * metrics["sharpe"])
                                        + (0.08 * risk_stats["sortino"])
                                        + (0.08 * float(np.clip(risk_stats["calmar"], -2.0, 4.0)))
                                        + (0.10 * max(metrics["max_drawdown"], -0.85))
                                        + (0.20 * (side_quality - 0.50))
                                        + (0.05 * (side_balance - 0.50))
                                        + (0.04 * (side_coverage - 0.22))
                                        + (0.10 * max(win_loss_ratio - 1.0, -0.5))
                                        + (0.10 * float(np.clip(entry_quality, 0.0, 1.2)))
                                        + (0.24 * (trend_alignment - 0.50))
                                        + (0.05 * float(min(min_day_realized, 50) / 50.0))
                                        + (0.06 * (day_trade_coverage - 0.5))
                                        - (30.0 * tail_penalty)
                                        - (0.00003 * float(trades))
                                    )
                                else:
                                    # Balanced objective: Sharpe/Sortino/Calmar + side quality + drawdown control.
                                    objective = (
                                        metrics["sharpe"]
                                        + (0.28 * risk_stats["sortino"])
                                        + (0.16 * float(np.clip(risk_stats["calmar"], -2.0, 4.0)))
                                        + (0.50 * metrics["total_return"])
                                        + (0.16 * max(metrics["max_drawdown"], -0.80))
                                        + (0.12 * max(metrics["profit_factor"] - 1.0, -0.5))
                                        + (0.52 * (side_quality - 0.50))
                                        + (0.08 * (side_balance - 0.50))
                                        + (0.08 * (side_coverage - 0.22))
                                        + (0.14 * max(win_loss_ratio - 1.0, -0.5))
                                        + (0.04 * float(np.clip(risk_stats["skew"], -1.5, 2.5)))
                                        + (0.14 * float(np.clip(entry_quality, 0.0, 1.2)))
                                        + (0.30 * (trend_alignment - 0.50))
                                        + (0.04 * float(min(min_day_realized, 50) / 50.0))
                                        + (0.08 * (day_trade_coverage - 0.5))
                                        - (34.0 * tail_penalty)
                                        - (0.00004 * float(trades))
                                    )
                                if best is None or objective > float(best["objective"]):
                                    best = {
                                        "objective": float(objective),
                                        "optimize_target": str(optimize_target).lower(),
                                        "direction": float(direction),
                                        "entry_method": str(entry_method),
                                        "risk_overlay": dict(overlay),
                                        "long_threshold_mult": float(long_mult),
                                        "short_threshold_mult": float(short_mult),
                                        "target_long_share": float(target_ls),
                                        "quantile": float(q),
                                        "threshold": float(threshold),
                                        "hold_bars": int(hold),
                                        "position": pos_overlay.astype(float),
                                        "trade_count": int(trades),
                                        "vector_metrics": metrics,
                                        "risk_stats": risk_stats,
                                        "trade_stats": trade_stats,
                                        "entry_quality_proxy": float(entry_quality),
                                        "trend_alignment": float(trend_alignment),
                                        "min_day_trade_count": int(min_day_realized),
                                        "day_trade_coverage": float(day_trade_coverage),
                                    }

    if best is None:
        raise ValueError("No valid quality position configuration found")
    return best
