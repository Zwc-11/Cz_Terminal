from __future__ import annotations

from .module_support import inject
from . import shared as _shared
from . import features as _features
from . import entry_methods as _entry_methods
from . import scoring as _scoring
from . import quality_search as _quality_search

inject(globals(), _shared, _features, _entry_methods, _scoring, _quality_search)
def _entry_quality_shields(
    *,
    score_dir: np.ndarray,
    long_threshold: float,
    short_threshold: float,
    entry_context: Dict[str, np.ndarray] | None,
    risk_mode: str = "normal",
) -> Tuple[np.ndarray, np.ndarray]:
    n = score_dir.size
    all_true = np.ones(n, dtype=bool)
    if entry_context is None or n == 0:
        return all_true, all_true

    c = entry_context
    required = [
        "ret_1",
        "mom_3",
        "trend_strength",
        "trend_long",
        "trend_macro",
        "ret_regime",
        "vol_z",
        "vol_ratio_15_90",
        "jump_proxy",
        "bb_z",
        "adx14",
        "chop14",
        "trend_persistence_32",
    ]
    if any(k not in c for k in required):
        return all_true, all_true

    if any(c[k].size != n for k in required):
        return all_true, all_true

    ret_1 = c["ret_1"]
    mom_3 = c["mom_3"]
    trend_anchor = c["trend_strength"] + 1.05 * c["trend_long"] + 0.75 * c["trend_macro"] + c["ret_regime"]
    vol_z = c["vol_z"]
    vol_ratio = c["vol_ratio_15_90"]
    jump_proxy = c["jump_proxy"]
    bb_z = c["bb_z"]
    adx = c["adx14"]
    chop = c["chop14"]
    persist32 = c["trend_persistence_32"]

    long_denom = max(abs(float(long_threshold)), 1e-9)
    short_denom = max(abs(float(short_threshold)), 1e-9)
    edge_long = np.maximum(score_dir, 0.0) / long_denom
    edge_short = np.maximum(-score_dir, 0.0) / short_denom

    edge_floor = 1.00 + 0.02 * np.maximum(vol_z - 1.8, 0.0) + 0.01 * np.maximum(vol_ratio - 1.7, 0.0)
    chase_floor = 0.0040 + 0.0008 * np.maximum(vol_z, 0.0)
    stress = (
        np.maximum(vol_z - 2.10, 0.0)
        + 0.45 * np.maximum(vol_ratio - 1.90, 0.0)
        + 0.30 * np.maximum(jump_proxy - 2.60, 0.0)
    )
    mode = str(risk_mode).lower()
    if mode == "protect":
        edge_floor = edge_floor + 0.05
        chase_floor = chase_floor - 0.0005
    elif mode == "lock":
        edge_floor = edge_floor + 0.12
        chase_floor = chase_floor - 0.0010

    trend_regime = ((adx > 19.0) & (chop < 58.0)) | (np.abs(trend_anchor) > 0.00045)
    chop_regime = (adx < 15.5) & (chop > 62.0)
    chase_long = (ret_1 > 0.0016 + 0.0004 * np.maximum(vol_z, 0.0)) & (vol_z > 1.35)
    chase_short = (ret_1 < -(0.0016 + 0.0004 * np.maximum(vol_z, 0.0))) & (vol_z > 1.35)

    long_gate = (
        (edge_long >= edge_floor)
        & (trend_anchor > -0.0012)
        & (~((mom_3 > chase_floor) & (vol_z > 1.8) & (ret_1 > 0.0015)))
        & (~chase_long)
        & (~(chop_regime & (edge_long < (edge_floor + 0.14))))
        & (stress < 2.8)
    )
    short_gate = (
        (edge_short >= edge_floor)
        & (trend_anchor < 0.0012)
        & (~((mom_3 < -chase_floor) & (vol_z > 1.8) & (ret_1 < -0.0015)))
        & (~chase_short)
        & (~(chop_regime & (edge_short < (edge_floor + 0.14))))
        & (stress < 2.8)
    )

    # In trending regimes, require pullback-style entries instead of breakout chasing.
    long_pullback = (~trend_regime) | ((ret_1 <= 0.0014) & (bb_z < 1.15) & (persist32 > -0.35))
    short_pullback = (~trend_regime) | ((ret_1 >= -0.0014) & (bb_z > -1.15) & (persist32 < 0.35))
    long_gate = long_gate & long_pullback
    short_gate = short_gate & short_pullback

    breakout_long = (
        (edge_long > 2.10)
        & (trend_anchor > 0.00005)
        & (mom_3 > 0.0)
        & (ret_1 > -0.0008)
    )
    breakout_short = (
        (edge_short > 2.10)
        & (trend_anchor < -0.00005)
        & (mom_3 < 0.0)
        & (ret_1 < 0.0008)
    )

    long_gate = long_gate | breakout_long
    short_gate = short_gate | breakout_short
    return long_gate.astype(bool), short_gate.astype(bool)


def _apply_adverse_position_exits(
    *,
    position: np.ndarray,
    score_dir: np.ndarray,
    long_threshold: float,
    short_threshold: float,
    entry_context: Dict[str, np.ndarray] | None,
    risk_mode: str = "normal",
) -> np.ndarray:
    if (
        entry_context is None
        or position.size == 0
        or score_dir.size != position.size
    ):
        return position.astype(float)

    required = [
        "ret_1",
        "mom_3",
        "trend_strength",
        "trend_long",
        "trend_macro",
        "ret_regime",
        "vol_z",
        "vol_ratio_15_90",
        "jump_proxy",
    ]
    if any(k not in entry_context for k in required):
        return position.astype(float)
    if any(entry_context[k].size != position.size for k in required):
        return position.astype(float)

    ret_1 = entry_context["ret_1"]
    mom_3 = entry_context["mom_3"]
    trend_anchor = (
        entry_context["trend_strength"]
        + 1.05 * entry_context["trend_long"]
        + 0.75 * entry_context["trend_macro"]
        + entry_context["ret_regime"]
    )
    vol_z = entry_context["vol_z"]
    vol_ratio = entry_context["vol_ratio_15_90"]
    jump_proxy = entry_context["jump_proxy"]
    mode = str(risk_mode).lower()

    out = np.zeros_like(position, dtype=float)
    curr_side = 0.0
    for i, tgt in enumerate(np.sign(position)):
        desired = float(tgt)
        if abs(desired) < 1e-12:
            curr_side = 0.0
            out[i] = 0.0
            continue

        if abs(curr_side) < 1e-12 or desired != curr_side:
            curr_side = desired

        if curr_side > 0.0:
            neg_anchor_thr = -0.00120
            neg_mom_thr = -0.00180
            neg_ret_thr = -0.00240
            vol_thr = 2.10
            volr_thr = 1.90
            jump_thr = 2.60
            if mode == "protect":
                neg_anchor_thr = -0.00085
                neg_mom_thr = -0.00125
                neg_ret_thr = -0.00200
                vol_thr = 1.85
                volr_thr = 1.75
                jump_thr = 2.35
            elif mode == "lock":
                neg_anchor_thr = -0.00065
                neg_mom_thr = -0.00100
                neg_ret_thr = -0.00175
                vol_thr = 1.65
                volr_thr = 1.60
                jump_thr = 2.10
            adverse = (
                (trend_anchor[i] < neg_anchor_thr and mom_3[i] < neg_mom_thr and vol_z[i] > 1.20)
                or (
                    ret_1[i] < neg_ret_thr
                    and (
                        vol_z[i] > vol_thr
                        or vol_ratio[i] > volr_thr
                        or jump_proxy[i] > jump_thr
                    )
                )
            )
            if adverse:
                curr_side = 0.0
        elif curr_side < 0.0:
            pos_anchor_thr = 0.00120
            pos_mom_thr = 0.00180
            pos_ret_thr = 0.00240
            vol_thr = 2.10
            volr_thr = 1.90
            jump_thr = 2.60
            if mode == "protect":
                pos_anchor_thr = 0.00085
                pos_mom_thr = 0.00125
                pos_ret_thr = 0.00200
                vol_thr = 1.85
                volr_thr = 1.75
                jump_thr = 2.35
            elif mode == "lock":
                pos_anchor_thr = 0.00065
                pos_mom_thr = 0.00100
                pos_ret_thr = 0.00175
                vol_thr = 1.65
                volr_thr = 1.60
                jump_thr = 2.10
            adverse = (
                (trend_anchor[i] > pos_anchor_thr and mom_3[i] > pos_mom_thr and vol_z[i] > 1.20)
                or (
                    ret_1[i] > pos_ret_thr
                    and (
                        vol_z[i] > vol_thr
                        or vol_ratio[i] > volr_thr
                        or jump_proxy[i] > jump_thr
                    )
                )
            )
            if adverse:
                curr_side = 0.0
        out[i] = curr_side

    return out


def _apply_regime_router_range_layer(
    *,
    long_sig: np.ndarray,
    short_sig: np.ndarray,
    score_dir: np.ndarray,
    long_threshold: float,
    short_threshold: float,
    entry_context: Dict[str, np.ndarray] | None,
    risk_mode: str = "normal",
) -> Tuple[np.ndarray, np.ndarray]:
    n = int(score_dir.size)
    if n == 0 or entry_context is None:
        return long_sig, short_sig

    required = [
        "ret_1",
        "mom_3",
        "bb_z",
        "rsi14",
        "adx14",
        "chop14",
        "vol_z",
        "vol_ratio_15_90",
        "jump_proxy",
        "trend_strength",
        "trend_long",
        "trend_macro",
        "ret_regime",
        "trend_persistence_32",
    ]
    if any(k not in entry_context for k in required):
        return long_sig, short_sig
    if any(entry_context[k].size != n for k in required):
        return long_sig, short_sig

    ret_1 = entry_context["ret_1"]
    mom_3 = entry_context["mom_3"]
    bb_z = entry_context["bb_z"]
    rsi14 = entry_context["rsi14"]
    adx = entry_context["adx14"]
    chop = entry_context["chop14"]
    vol_z = entry_context["vol_z"]
    vol_ratio = entry_context["vol_ratio_15_90"]
    jump_proxy = entry_context["jump_proxy"]
    persist32 = entry_context["trend_persistence_32"]
    trend_anchor = (
        entry_context["trend_strength"]
        + 1.05 * entry_context["trend_long"]
        + 0.80 * entry_context["trend_macro"]
        + entry_context["ret_regime"]
    )

    mode = str(risk_mode).lower()
    adx_cut = 17.5
    chop_cut = 60.5
    max_volz = 2.10
    max_volr = 1.85
    max_jump = 2.65
    bb_gate = 1.20
    rsi_low = 44.0
    rsi_high = 56.0
    if mode == "protect":
        adx_cut = 16.5
        chop_cut = 61.0
        max_volz = 1.95
        max_volr = 1.75
        max_jump = 2.45
        bb_gate = 1.28
        rsi_low = 43.0
        rsi_high = 57.0
    elif mode == "lock":
        adx_cut = 15.5
        chop_cut = 61.5
        max_volz = 1.80
        max_volr = 1.65
        max_jump = 2.25
        bb_gate = 1.35
        rsi_low = 42.0
        rsi_high = 58.0

    range_regime = (
        ((adx < adx_cut) | (chop > chop_cut))
        & (vol_z < max_volz)
        & (vol_ratio < max_volr)
        & (jump_proxy < max_jump)
        & (np.abs(trend_anchor) < 0.00055)
        & (np.abs(persist32) < 0.35)
    )
    idle = ~(long_sig | short_sig)
    abs_thr = max(abs(float(long_threshold)), abs(float(short_threshold)), 1e-9)
    score_not_breakout = np.abs(score_dir) < (1.55 * abs_thr)

    # Conservative mean-reversion entries only in neutral/ranging regime.
    long_rev = (
        range_regime
        & idle
        & score_not_breakout
        & (bb_z < -bb_gate)
        & (rsi14 < rsi_low)
        & (ret_1 <= 0.0002)
        & (mom_3 <= 0.0008)
        & (~((ret_1 < -0.0020) & (vol_z > 1.65)))
    )
    short_rev = (
        range_regime
        & idle
        & score_not_breakout
        & (bb_z > bb_gate)
        & (rsi14 > rsi_high)
        & (ret_1 >= -0.0002)
        & (mom_3 >= -0.0008)
        & (~((ret_1 > 0.0020) & (vol_z > 1.65)))
    )

    long_out = (long_sig | long_rev).astype(bool)
    short_out = (short_sig | short_rev).astype(bool)
    return long_out, short_out


def _position_from_params(
    score: np.ndarray,
    *,
    direction: float,
    threshold: float,
    hold_bars: int,
    size_with_confidence: bool = False,
    conf_min_mult: float = 0.80,
    conf_max_mult: float = 1.35,
    entry_context: Dict[str, np.ndarray] | None = None,
    entry_method: str = "baseline_score",
    long_threshold_mult: float = 1.0,
    short_threshold_mult: float = 1.0,
    risk_mode: str = "normal",
) -> np.ndarray:
    score_dir = score * float(direction)
    long_gate, short_gate = _entry_method_gates(
        score_dir=score_dir,
        entry_context=entry_context,
        entry_method=str(entry_method),
    )
    if entry_context is not None and str(entry_method) == "paper_macro_trend_follow":
        required = ["trend_strength", "trend_long", "trend_macro", "ret_regime"]
        if all(k in entry_context and entry_context[k].size == score_dir.size for k in required):
            trend_anchor = (
                entry_context["trend_strength"]
                + 1.05 * entry_context["trend_long"]
                + 0.85 * entry_context["trend_macro"]
                + entry_context["ret_regime"]
            )
            denom = float(np.nanmedian(np.abs(trend_anchor)))
            if not np.isfinite(denom) or denom <= 1e-12:
                denom = 1e-12
            scale = float(np.nanmedian(np.abs(score_dir)) / denom) if np.nanmedian(np.abs(score_dir)) > 0 else 1.0
            score_dir = trend_anchor * scale
            long_gate, short_gate = _entry_method_gates(
                score_dir=score_dir,
                entry_context=entry_context,
                entry_method=str(entry_method),
            )
    long_threshold = float(threshold) * float(long_threshold_mult)
    short_threshold = float(threshold) * float(short_threshold_mult)
    if entry_context is not None:
        required = ["trend_strength", "trend_long", "trend_macro", "ret_regime"]
        if all(k in entry_context and entry_context[k].size == score_dir.size for k in required):
            trend_anchor = (
                entry_context["trend_strength"]
                + 1.05 * entry_context["trend_long"]
                + 0.75 * entry_context["trend_macro"]
                + entry_context["ret_regime"]
            )
            bull = trend_anchor > 0.00035
            bear = trend_anchor < -0.00035
            long_thr_arr = np.full(score_dir.size, long_threshold, dtype=float)
            short_thr_arr = np.full(score_dir.size, short_threshold, dtype=float)
            long_thr_arr = np.where(bull, long_thr_arr * 0.90, long_thr_arr)
            short_thr_arr = np.where(bull, short_thr_arr * 1.20, short_thr_arr)
            long_thr_arr = np.where(bear, long_thr_arr * 1.20, long_thr_arr)
            short_thr_arr = np.where(bear, short_thr_arr * 0.90, short_thr_arr)
            # Strong-trend counter-side hardening: suppress fade trades when trend persistence is high.
            if all(
                k in entry_context and entry_context[k].size == score_dir.size
                for k in ["adx14", "chop14", "trend_persistence_96"]
            ):
                adx = entry_context["adx14"]
                chop = entry_context["chop14"]
                p96 = entry_context["trend_persistence_96"]
                bull_strong = bull & (adx > 22.0) & (chop < 56.0) & (p96 > 0.12)
                bear_strong = bear & (adx > 22.0) & (chop < 56.0) & (p96 < -0.12)
                short_thr_arr = np.where(bull_strong, short_thr_arr * 1.85, short_thr_arr)
                long_thr_arr = np.where(bear_strong, long_thr_arr * 1.85, long_thr_arr)
            long_sig = (score_dir > long_thr_arr) & long_gate
            short_sig = (score_dir < -short_thr_arr) & short_gate
        else:
            long_sig = (score_dir > long_threshold) & long_gate
            short_sig = (score_dir < -short_threshold) & short_gate
    else:
        long_sig = (score_dir > long_threshold) & long_gate
        short_sig = (score_dir < -short_threshold) & short_gate

    if entry_context is not None:
        shield_long, shield_short = _entry_quality_shields(
            score_dir=score_dir,
            long_threshold=long_threshold,
            short_threshold=short_threshold,
            entry_context=entry_context,
            risk_mode=str(risk_mode),
        )
        if shield_long.size == long_sig.size and shield_short.size == short_sig.size:
            long_sig = long_sig & shield_long
            short_sig = short_sig & shield_short

        global_long, global_short = _global_directional_gates(entry_context)
        if global_long.size == long_sig.size and global_short.size == short_sig.size:
            long_sig = long_sig & global_long
            short_sig = short_sig & global_short
        long_sig, short_sig = _apply_shock_cooldown_to_signals(
            long_sig=long_sig,
            short_sig=short_sig,
            entry_context=entry_context,
            risk_mode=str(risk_mode),
        )
        router_entry_methods = {
            "paper_soft_nn_confidence",
            "paper_ru_ml_ma",
            "paper_intraday_rf_br",
            "paper_lasso_factor_regime",
            "paper_rf_intraday_prob",
            "paper_onchain_lstm_regime",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
        }
        if str(entry_method) in router_entry_methods:
            long_sig, short_sig = _apply_regime_router_range_layer(
                long_sig=long_sig,
                short_sig=short_sig,
                score_dir=score_dir,
                long_threshold=long_threshold,
                short_threshold=short_threshold,
                entry_context=entry_context,
                risk_mode=str(risk_mode),
            )

    raw = np.where(long_sig, 1.0, np.where(short_sig, -1.0, 0.0))
    held = _apply_min_hold(raw, hold_bars=max(int(hold_bars), 1))
    held = _apply_adverse_position_exits(
        position=held,
        score_dir=score_dir,
        long_threshold=long_threshold,
        short_threshold=short_threshold,
        entry_context=entry_context,
        risk_mode=str(risk_mode),
    )
    if not size_with_confidence:
        return held

    # Confidence scaling is piecewise constant per position segment.
    long_denom = max(abs(float(long_threshold)), 1e-9)
    short_denom = max(abs(float(short_threshold)), 1e-9)
    conf = np.where(score_dir >= 0.0, np.abs(score_dir) / long_denom, np.abs(score_dir) / short_denom)
    conf_mult = np.clip(0.85 + 0.45 * (conf - 1.0), float(conf_min_mult), float(conf_max_mult))

    out = np.zeros_like(held, dtype=float)
    curr_side = 0.0
    curr_mult = 0.0
    for i, side in enumerate(held):
        s = float(side)
        if s != curr_side:
            curr_side = s
            curr_mult = float(conf_mult[i]) if abs(curr_side) > 0.0 else 0.0
        out[i] = curr_side * curr_mult
    return out
