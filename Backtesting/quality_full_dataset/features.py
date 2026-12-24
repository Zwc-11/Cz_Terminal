from __future__ import annotations

from typing import Dict, Tuple
import math
import numpy as np
import pandas as pd

def _rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    up = delta.clip(lower=0)
    down = -delta.clip(upper=0)
    rs = up.rolling(period).mean() / down.rolling(period).mean().replace(0, np.nan)
    return (100.0 - (100.0 / (1.0 + rs))).fillna(50.0)


def _build_feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = df[["ts", "open", "high", "low", "close", "volume"]].copy()
    close = out["close"]
    volume = out["volume"]

    out["ret_1"] = np.log(close / close.shift(1)).fillna(0.0)
    out["mom_3"] = np.log(close / close.shift(3)).fillna(0.0)
    out["mom_5"] = np.log(close / close.shift(5)).fillna(0.0)
    out["mom_10"] = np.log(close / close.shift(10)).fillna(0.0)
    out["mom_30"] = np.log(close / close.shift(30)).fillna(0.0)
    out["mom_60"] = np.log(close / close.shift(60)).fillna(0.0)
    out["mom_120"] = np.log(close / close.shift(120)).fillna(0.0)
    out["mom_240"] = np.log(close / close.shift(240)).fillna(0.0)
    out["mom_480"] = np.log(close / close.shift(480)).fillna(0.0)

    # Statistical regime descriptors for more robust signal gating.
    ret_mean_30 = out["ret_1"].rolling(30).mean()
    ret_std_30 = out["ret_1"].rolling(30).std()
    out["trend_tstat"] = (ret_mean_30 / ((ret_std_30 / math.sqrt(30.0)) + 1e-12)).replace(
        [np.inf, -np.inf], 0.0
    ).fillna(0.0)
    vol15 = out["ret_1"].rolling(15).std()
    vol90 = out["ret_1"].rolling(90).std()
    out["vol_ratio_15_90"] = (vol15 / (vol90 + 1e-12)).replace([np.inf, -np.inf], 1.0).fillna(1.0)
    ret_ewm_fast = out["ret_1"].ewm(span=8, adjust=False).mean()
    ret_ewm_slow = out["ret_1"].ewm(span=34, adjust=False).mean()
    out["ret_regime"] = (ret_ewm_fast - ret_ewm_slow).replace([np.inf, -np.inf], 0.0).fillna(0.0)

    ema20 = close.ewm(span=20, adjust=False).mean()
    ema80 = close.ewm(span=80, adjust=False).mean()
    ema200 = close.ewm(span=200, adjust=False).mean()
    ema400 = close.ewm(span=400, adjust=False).mean()
    out["trend_strength"] = (ema20 - ema80) / close
    out["trend_long"] = (ema80 - ema200) / close
    out["ema_20_200"] = (ema20 - ema200) / close
    out["trend_macro"] = (ema200 - ema400) / close

    out["range_pct"] = ((out["high"] - out["low"]) / close).fillna(0.0)
    out["body_pct"] = ((out["close"] - out["open"]) / close).fillna(0.0)

    vol = out["ret_1"].rolling(60).std().fillna(0.0)
    vol_mean = vol.rolling(240).mean()
    vol_std = vol.rolling(240).std()
    out["vol_z"] = ((vol - vol_mean) / vol_std).replace([np.inf, -np.inf], 0.0).fillna(0.0)

    volu_mean = volume.rolling(120).mean()
    volu_std = volume.rolling(120).std()
    out["volume_z"] = ((volume - volu_mean) / volu_std).replace([np.inf, -np.inf], 0.0).fillna(0.0)

    out["rsi14"] = _rsi(close, 14)
    sma20 = close.rolling(20).mean()
    std20 = close.rolling(20).std()
    out["bb_z"] = ((close - sma20) / (2.0 * std20)).replace([np.inf, -np.inf], 0.0).fillna(0.0)
    out["amihud"] = (out["ret_1"].abs() / (volume + 1e-9)).fillna(0.0)
    out["volmom"] = np.log((volume.rolling(6).mean() + 1e-9) / (volume.rolling(24).mean() + 1e-9)).fillna(0.0)

    # Regime diagnostics to avoid late-chase entries in stressed microstructure.
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (out["high"] - out["low"]).abs(),
            (out["high"] - prev_close).abs(),
            (out["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    out["atr14"] = (tr.rolling(14).mean() / close).replace([np.inf, -np.inf], 0.0).fillna(0.0)

    up_move = out["high"].diff()
    down_move = -out["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0.0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0.0), down_move, 0.0)
    tr14 = tr.rolling(14).sum()
    plus_di = 100.0 * (pd.Series(plus_dm, index=out.index).rolling(14).sum() / (tr14 + 1e-12))
    minus_di = 100.0 * (pd.Series(minus_dm, index=out.index).rolling(14).sum() / (tr14 + 1e-12))
    dx = 100.0 * ((plus_di - minus_di).abs() / (plus_di + minus_di + 1e-12))
    out["adx14"] = dx.rolling(14).mean().replace([np.inf, -np.inf], 0.0).fillna(0.0)

    hh14 = out["high"].rolling(14).max()
    ll14 = out["low"].rolling(14).min()
    chop = 100.0 * np.log10((tr.rolling(14).sum() + 1e-12) / ((hh14 - ll14) + 1e-12)) / np.log10(14.0)
    out["chop14"] = chop.replace([np.inf, -np.inf], 50.0).fillna(50.0)
    out["trend_persistence_32"] = np.sign(out["ret_1"]).rolling(32).mean().fillna(0.0)
    out["trend_persistence_96"] = np.sign(out["ret_1"]).rolling(96).mean().fillna(0.0)

    return out.replace([np.inf, -np.inf], 0.0).fillna(0.0)


LABEL_COLUMN = "ret_fwd_1"
_NON_FEATURE_COLUMNS = frozenset({"ts", "open", "high", "low", "close", "volume"})


def _build_labels(df: pd.DataFrame) -> pd.DataFrame:
    """Forward-return label, kept OUT of the feature frame so it cannot be read
    as a feature (AUDIT.md Phase 3/4 leakage quarantine). ret_fwd_1[t] =
    log(close[t+1] / close[t]) -- knowable only after bar t+1, so only eval /
    selection code may consume it, and only via this explicit frame."""
    close = df["close"]
    fwd = np.log(close.shift(-1) / close).fillna(0.0)
    return pd.DataFrame({"ts": df["ts"].to_numpy(), LABEL_COLUMN: fwd.to_numpy()})


def _assert_no_label_leakage(
    feat: pd.DataFrame, fwd_ret: np.ndarray, *, threshold: float = 0.999
) -> None:
    """Pre-run canary: no FEATURE column may be (near-)identical to the forward
    return or a FUTURE shift of it -- that is lookahead. Raises on violation.

    Only non-positive shifts are checked: label.shift(-k)[t] = ret_fwd_1[t+k] is
    future information for k >= 0. Positive shifts are past values (e.g. ret_1 is
    definitionally ret_fwd_1 shifted +1) and are legitimate, so they are excluded.
    A genuine predictive feature correlates weakly with forward returns; a
    correlation at/above `threshold` means the column IS the label.
    """
    label = pd.Series(np.asarray(fwd_ret, dtype=float))
    feature_cols = [c for c in feat.columns if c not in _NON_FEATURE_COLUMNS]
    for col in feature_cols:
        column = feat[col].reset_index(drop=True)
        for shift in (0, -1, -2):
            # dropna is required: label.shift() introduces NaN at the ends, and
            # correlation must be computed over aligned, valid rows.
            paired = pd.concat([column, label.shift(shift)], axis=1).dropna()
            feature_values = paired.iloc[:, 0]
            label_values = paired.iloc[:, 1]
            # A constant series has an undefined correlation and cannot encode the
            # (varying) forward return, so it cannot be leakage.
            if feature_values.std() == 0.0 or label_values.std() == 0.0:
                continue
            corr = feature_values.corr(label_values)
            if abs(corr) >= threshold:
                raise ValueError(
                    f"Label leakage: feature '{col}' correlates {float(corr):.4f} with the "
                    f"forward return (shift={shift}); features must not encode the label."
                )


def _build_entry_context(feat: pd.DataFrame) -> Dict[str, np.ndarray]:
    cols = [
        "ret_1",
        "mom_3",
        "mom_5",
        "mom_10",
        "mom_30",
        "mom_60",
        "mom_120",
        "mom_240",
        "mom_480",
        "trend_strength",
        "trend_long",
        "trend_macro",
        "ema_20_200",
        "vol_z",
        "volume_z",
        "volmom",
        "rsi14",
        "bb_z",
        "range_pct",
        "amihud",
        "trend_tstat",
        "vol_ratio_15_90",
        "ret_regime",
        "atr14",
        "adx14",
        "chop14",
        "trend_persistence_32",
        "trend_persistence_96",
    ]
    ctx = {c: feat[c].to_numpy(dtype=float) for c in cols}
    # Against the usual value so far. The median of the whole history would know the future.
    ctx["amihud_scaled"] = np.abs(ctx["amihud"]) / _median_so_far(np.abs(ctx["amihud"]))
    ctx["tox_proxy"] = np.abs(ctx["ret_1"]) * (1.0 + np.maximum(ctx["volume_z"], 0.0))
    ctx["jump_proxy"] = np.abs(ctx["ret_1"]) * 1000.0
    ctx["flow_impulse"] = 0.70 * ctx["volume_z"] + 0.30 * ctx["volmom"]
    ctx["trend_combo"] = 0.58 * ctx["trend_strength"] + 0.42 * ctx["trend_long"]
    return ctx


def _median_so_far(x: np.ndarray, floor: float = 1e-12) -> np.ndarray:
    """For each row the median of this row and all earlier ones, never below ``floor``."""
    seen = pd.Series(np.asarray(x, dtype=float)).expanding(min_periods=1).median()
    return np.maximum(seen.fillna(floor).to_numpy(dtype=float), floor)


def _slice_entry_context(ctx: Dict[str, np.ndarray] | None, mask: np.ndarray) -> Dict[str, np.ndarray] | None:
    if ctx is None:
        return None
    return {k: v[mask] for k, v in ctx.items()}


def _global_directional_gates(entry_context: Dict[str, np.ndarray] | None) -> Tuple[np.ndarray, np.ndarray]:
    if entry_context is None:
        empty = np.array([], dtype=bool)
        return empty, empty

    c = entry_context
    n = int(c["ret_1"].size)

    fast_up_votes = (
        (c["ret_1"] > 0.0).astype(np.int8)
        + (c["mom_3"] > 0.0).astype(np.int8)
        + (c["mom_10"] > 0.0).astype(np.int8)
        + (c["trend_strength"] > 0.0).astype(np.int8)
    )
    fast_dn_votes = (
        (c["ret_1"] < 0.0).astype(np.int8)
        + (c["mom_3"] < 0.0).astype(np.int8)
        + (c["mom_10"] < 0.0).astype(np.int8)
        + (c["trend_strength"] < 0.0).astype(np.int8)
    )
    med_up_votes = (
        (c["mom_30"] > 0.0).astype(np.int8)
        + (c["mom_60"] > 0.0).astype(np.int8)
        + (c["trend_long"] > 0.0).astype(np.int8)
        + (c["ema_20_200"] > 0.0).astype(np.int8)
    )
    med_dn_votes = (
        (c["mom_30"] < 0.0).astype(np.int8)
        + (c["mom_60"] < 0.0).astype(np.int8)
        + (c["trend_long"] < 0.0).astype(np.int8)
        + (c["ema_20_200"] < 0.0).astype(np.int8)
    )
    macro_up_votes = (
        (c["mom_120"] > 0.0).astype(np.int8)
        + (c["mom_240"] > 0.0).astype(np.int8)
        + (c["mom_480"] > 0.0).astype(np.int8)
        + (c["trend_macro"] > 0.0).astype(np.int8)
    )
    macro_dn_votes = (
        (c["mom_120"] < 0.0).astype(np.int8)
        + (c["mom_240"] < 0.0).astype(np.int8)
        + (c["mom_480"] < 0.0).astype(np.int8)
        + (c["trend_macro"] < 0.0).astype(np.int8)
    )

    strong_up = (
        (fast_up_votes >= 3)
        & (med_up_votes >= 3)
        & ((macro_up_votes >= 3) | (c["trend_tstat"] > 0.35) | (c["ret_regime"] > 0.0))
    )
    strong_dn = (
        (fast_dn_votes >= 3)
        & (med_dn_votes >= 3)
        & ((macro_dn_votes >= 3) | (c["trend_tstat"] < -0.35) | (c["ret_regime"] < 0.0))
    )

    hard_up = (
        (macro_up_votes >= 3)
        & (c["trend_tstat"] > 0.65)
        & (c["ret_regime"] > 0.0)
        & (c["vol_ratio_15_90"] < 1.55)
    )
    hard_dn = (
        (macro_dn_votes >= 3)
        & (c["trend_tstat"] < -0.65)
        & (c["ret_regime"] < 0.0)
        & (c["vol_ratio_15_90"] < 1.55)
    )

    adx = c.get("adx14", np.zeros(n, dtype=float))
    chop = c.get("chop14", np.full(n, 50.0, dtype=float))
    persist32 = c.get("trend_persistence_32", np.zeros(n, dtype=float))
    persist96 = c.get("trend_persistence_96", np.zeros(n, dtype=float))
    trend_anchor = c["trend_strength"] + 1.15 * c["trend_long"] + 0.85 * c["trend_macro"] + 0.9 * c["ret_regime"]
    trending_regime = (
        ((adx > 20.0) & (chop < 57.0))
        | (np.abs(c["trend_tstat"]) > 0.85)
        | (np.abs(persist96) > 0.18)
    )
    strongly_up = trending_regime & (trend_anchor > 0.00035)
    strongly_dn = trending_regime & (trend_anchor < -0.00035)

    neutral = ~(strong_up | strong_dn)
    long_allowed = (strong_up | neutral) & (~hard_dn)
    short_allowed = (strong_dn | neutral) & (~hard_up)

    if n > 0:
        long_allowed = np.where(hard_up, True, long_allowed)
        short_allowed = np.where(hard_dn, True, short_allowed)
        short_allowed = np.where(hard_up, False, short_allowed)
        long_allowed = np.where(hard_dn, False, long_allowed)

    # Directional hysteresis: in strong trend regimes, suppress forced counter-side entries.
    long_recovery = (c["mom_3"] > 0.0) & (c["ret_1"] <= 0.0015) & (persist32 > -0.25)
    short_recovery = (c["mom_3"] < 0.0) & (c["ret_1"] >= -0.0015) & (persist32 < 0.25)
    long_allowed = np.where(strongly_dn, long_recovery, long_allowed)
    short_allowed = np.where(strongly_up, short_recovery, short_allowed)

    # Macro bias: suppress counter-trend side during persistent regimes.
    macro_up = (persist96 > 0.05) & (c["trend_macro"] > 0.0) & (adx > 18.0) & (chop < 58.0)
    macro_dn = (persist96 < -0.05) & (c["trend_macro"] < 0.0) & (adx > 18.0) & (chop < 58.0)
    short_allowed = np.where(macro_up, False, short_allowed)
    long_allowed = np.where(macro_dn, False, long_allowed)
    return long_allowed.astype(bool), short_allowed.astype(bool)


def _apply_shock_cooldown_to_signals(
    *,
    long_sig: np.ndarray,
    short_sig: np.ndarray,
    entry_context: Dict[str, np.ndarray] | None,
    risk_mode: str = "normal",
) -> Tuple[np.ndarray, np.ndarray]:
    if entry_context is None:
        return long_sig, short_sig
    required = [
        "jump_proxy",
        "vol_z",
        "vol_ratio_15_90",
        "trend_strength",
        "trend_long",
        "trend_macro",
        "ret_regime",
        "ret_1",
        "mom_3",
    ]
    n = long_sig.size
    if n == 0 or short_sig.size != n:
        return long_sig, short_sig
    if any(k not in entry_context for k in required):
        return long_sig, short_sig
    if any(entry_context[k].size != n for k in required):
        return long_sig, short_sig

    c = entry_context
    mode = str(risk_mode).lower()
    cooldown_bars = 2
    if mode == "protect":
        cooldown_bars = 3
    elif mode == "lock":
        cooldown_bars = 4

    shock = (
        (c["jump_proxy"] > 2.45)
        | (c["vol_z"] > 2.0)
        | (c["vol_ratio_15_90"] > 1.85)
    )
    trend_anchor = c["trend_strength"] + 1.1 * c["trend_long"] + 0.8 * c["trend_macro"] + c["ret_regime"]

    long_out = long_sig.astype(bool).copy()
    short_out = short_sig.astype(bool).copy()
    cd = 0
    for i in range(n):
        if bool(shock[i]):
            cd = cooldown_bars
        if cd > 0:
            allow_long_escape = (
                (trend_anchor[i] > 0.0002)
                and (c["mom_3"][i] > 0.0)
                and (c["ret_1"][i] <= 0.0012)
            )
            allow_short_escape = (
                (trend_anchor[i] < -0.0002)
                and (c["mom_3"][i] < 0.0)
                and (c["ret_1"][i] >= -0.0012)
            )
            if not allow_long_escape:
                long_out[i] = False
            if not allow_short_escape:
                short_out[i] = False
            cd -= 1

    return long_out, short_out


def _entry_trend_alignment(
    *,
    position: np.ndarray,
    entry_context: Dict[str, np.ndarray] | None,
) -> float:
    if entry_context is None or position.size == 0:
        return 0.5
    side = np.sign(position)
    prev = np.concatenate(([0.0], side[:-1]))
    entry_mask = (side != 0.0) & (side != prev)
    if not np.any(entry_mask):
        return 0.5
    long_allowed, short_allowed = _global_directional_gates(entry_context)
    if long_allowed.size != side.size or short_allowed.size != side.size:
        return 0.5
    aligned = (
        ((side[entry_mask] > 0.0) & long_allowed[entry_mask])
        | ((side[entry_mask] < 0.0) & short_allowed[entry_mask])
    )
    return float(np.mean(aligned))


def _entry_method_gates(
    *,
    score_dir: np.ndarray,
    entry_context: Dict[str, np.ndarray] | None,
    entry_method: str,
) -> Tuple[np.ndarray, np.ndarray]:
    n = score_dir.size
    all_true = np.ones(n, dtype=bool)
    if entry_context is None or entry_method == "baseline_score":
        return all_true, all_true

    c = entry_context
    trend_up = (c["trend_strength"] > 0.0) & (c["trend_long"] > -0.0006)
    trend_dn = (c["trend_strength"] < 0.0) & (c["trend_long"] < 0.0006)
    mom_up = (c["mom_3"] > 0.0) | (c["mom_5"] > 0.0)
    mom_dn = (c["mom_3"] < 0.0) | (c["mom_5"] < 0.0)
    swing_up = (c["mom_30"] > 0.0) & (c["mom_60"] > 0.0) & ((c["mom_120"] > 0.0) | (c["trend_long"] > 0.0))
    swing_dn = (c["mom_30"] < 0.0) & (c["mom_60"] < 0.0) & ((c["mom_120"] < 0.0) | (c["trend_long"] < 0.0))

    if entry_method == "paper_2602_ofi_regime":
        stable_liq = (c["amihud_scaled"] < 1.9) & (c["vol_z"] < 1.35) & (c["jump_proxy"] < 1.95)
        return stable_liq & trend_up & mom_up, stable_liq & trend_dn & mom_dn

    if entry_method == "paper_soft_nn_confidence":
        regime = np.abs(c["ema_20_200"]) + 0.6 * np.abs(c["trend_long"])
        common = (c["vol_z"] < 1.85) & (c["rsi14"] > 36.0) & (c["rsi14"] < 64.0) & (regime > 0.0012)
        return common & (c["ema_20_200"] > -0.0006), common & (c["ema_20_200"] < 0.0006)

    if entry_method == "paper_lasso_factor_regime":
        low_noise = (c["vol_z"] < 1.55) & (c["flow_impulse"] > -1.2)
        long_gate = low_noise & (c["mom_10"] > 0.0) & (c["trend_long"] > -0.0004)
        short_gate = low_noise & (c["mom_10"] < 0.0) & (c["trend_long"] < 0.0004)
        return long_gate, short_gate

    if entry_method == "paper_vpin_toxicity_filter":
        low_toxicity = (c["tox_proxy"] < 2.00) & (c["jump_proxy"] < 2.2) & (c["vol_z"] < 1.65)
        return low_toxicity & (trend_up | mom_up), low_toxicity & (trend_dn | mom_dn)

    if entry_method == "paper_rsi_sma_reversal":
        low_stress = (c["vol_z"] < 1.5) & (c["jump_proxy"] < 2.0)
        macro_up = (c["trend_persistence_96"] > 0.12) & (c["trend_macro"] > 0.0)
        macro_dn = (c["trend_persistence_96"] < -0.12) & (c["trend_macro"] < 0.0)
        long_gate = low_stress & (c["bb_z"] < -0.40) & (c["rsi14"] < 43.0) & (~macro_dn)
        short_gate = low_stress & (c["bb_z"] > 0.40) & (c["rsi14"] > 57.0) & (~macro_up)
        return long_gate, short_gate

    if entry_method == "paper_rf_intraday_prob":
        long_votes = (
            (c["mom_3"] > 0.0).astype(np.int8)
            + (c["mom_10"] > 0.0).astype(np.int8)
            + (c["trend_strength"] > 0.0).astype(np.int8)
            + (c["flow_impulse"] > -0.2).astype(np.int8)
            + (c["vol_z"] < 1.7).astype(np.int8)
        )
        short_votes = (
            (c["mom_3"] < 0.0).astype(np.int8)
            + (c["mom_10"] < 0.0).astype(np.int8)
            + (c["trend_strength"] < 0.0).astype(np.int8)
            + (c["flow_impulse"] > -0.2).astype(np.int8)
            + (c["vol_z"] < 1.7).astype(np.int8)
        )
        return long_votes >= 4, short_votes >= 4

    if entry_method == "paper_causal_impulse":
        cont_ok = c["range_pct"] < 0.010
        long_gate = cont_ok & (c["ret_1"] > 0.0) & (c["mom_3"] > 0.0) & (c["trend_combo"] > -0.0008)
        short_gate = cont_ok & (c["ret_1"] < 0.0) & (c["mom_3"] < 0.0) & (c["trend_combo"] < 0.0008)
        return long_gate, short_gate

    if entry_method == "paper_onchain_lstm_regime":
        stable_regime = (np.abs(c["trend_long"]) > 0.00045) & (c["vol_z"] < 1.95) & (c["flow_impulse"] > -0.9)
        return stable_regime & trend_up, stable_regime & trend_dn

    if entry_method == "paper_swing_cn_trend_timing":
        swing_regime = (c["vol_ratio_15_90"] < 1.40) & (c["vol_z"] < 1.75) & (c["jump_proxy"] < 2.10)
        long_gate = swing_regime & swing_up & (c["trend_tstat"] > 0.35) & (c["ret_regime"] > -0.00006)
        short_gate = swing_regime & swing_dn & (c["trend_tstat"] < -0.35) & (c["ret_regime"] < 0.00006)
        return long_gate, short_gate

    if entry_method == "paper_scalp_jp_causal_ofi":
        low_noise = (c["range_pct"] < 0.0065) & (c["vol_z"] < 1.90) & (c["amihud_scaled"] < 1.75)
        impulse_up = (c["ret_1"] > 0.0) & (c["mom_3"] > 0.0) & (c["flow_impulse"] > 0.0)
        impulse_dn = (c["ret_1"] < 0.0) & (c["mom_3"] < 0.0) & (c["flow_impulse"] < 0.0)
        return low_noise & impulse_up & trend_up, low_noise & impulse_dn & trend_dn

    if entry_method == "paper_swing_tr_rsi_sma_rf":
        calm = (c["vol_z"] < 1.75) & (c["vol_ratio_15_90"] < 1.45) & (c["jump_proxy"] < 2.20)
        long_votes = (
            (c["mom_10"] > 0.0).astype(np.int8)
            + (c["mom_30"] > 0.0).astype(np.int8)
            + (c["mom_60"] > 0.0).astype(np.int8)
            + (c["trend_strength"] > 0.0).astype(np.int8)
            + (c["ema_20_200"] > 0.0).astype(np.int8)
            + (c["rsi14"] > 48.0).astype(np.int8)
            + (c["bb_z"] > -0.7).astype(np.int8)
        )
        short_votes = (
            (c["mom_10"] < 0.0).astype(np.int8)
            + (c["mom_30"] < 0.0).astype(np.int8)
            + (c["mom_60"] < 0.0).astype(np.int8)
            + (c["trend_strength"] < 0.0).astype(np.int8)
            + (c["ema_20_200"] < 0.0).astype(np.int8)
            + (c["rsi14"] < 52.0).astype(np.int8)
            + (c["bb_z"] < 0.7).astype(np.int8)
        )
        return calm & (long_votes >= 5), calm & (short_votes >= 5)

    if entry_method == "paper_intraday_rf_br":
        quality = (c["vol_z"] < 1.95) & (c["jump_proxy"] < 2.35) & (c["flow_impulse"] > -0.9)
        long_votes = (
            (c["mom_3"] > 0.0).astype(np.int8)
            + (c["mom_10"] > 0.0).astype(np.int8)
            + (c["trend_tstat"] > 0.0).astype(np.int8)
            + (c["ret_regime"] > 0.0).astype(np.int8)
            + (c["trend_strength"] > 0.0).astype(np.int8)
            + (c["volume_z"] > -0.6).astype(np.int8)
        )
        short_votes = (
            (c["mom_3"] < 0.0).astype(np.int8)
            + (c["mom_10"] < 0.0).astype(np.int8)
            + (c["trend_tstat"] < 0.0).astype(np.int8)
            + (c["ret_regime"] < 0.0).astype(np.int8)
            + (c["trend_strength"] < 0.0).astype(np.int8)
            + (c["volume_z"] > -0.6).astype(np.int8)
        )
        return quality & (long_votes >= 4), quality & (short_votes >= 4)

    if entry_method == "paper_macro_trend_follow":
        macro_up = (c["trend_persistence_96"] > 0.06) & (c["trend_macro"] > 0.0) & (c["adx14"] > 18.0)
        macro_dn = (c["trend_persistence_96"] < -0.06) & (c["trend_macro"] < 0.0) & (c["adx14"] > 18.0)
        calm = (c["vol_z"] < 2.25) & (c["jump_proxy"] < 2.9)
        return calm & macro_up, calm & macro_dn

    if entry_method == "paper_adaptive_trend_follow":
        trending = (c["adx14"] > 20.0) & (c["chop14"] < 57.0)
        calm = (c["vol_z"] < 2.1) & (c["jump_proxy"] < 2.7)
        long_gate = (
            trending
            & calm
            & (c["trend_strength"] > 0.0)
            & (c["trend_long"] > 0.0)
            & (c["ret_regime"] > 0.0)
            & (c["bb_z"] < 1.45)
        )
        short_gate = (
            trending
            & calm
            & (c["trend_strength"] < 0.0)
            & (c["trend_long"] < 0.0)
            & (c["ret_regime"] < 0.0)
            & (c["bb_z"] > -1.45)
        )
        return long_gate, short_gate

    if entry_method == "paper_entropy_regime_blend":
        trend_anchor = c["trend_strength"] + 1.10 * c["trend_long"] + 0.85 * c["trend_macro"] + c["ret_regime"]
        range_regime = (
            ((c["adx14"] < 19.5) | (c["chop14"] > 58.5))
            & (c["vol_z"] < 1.90)
            & (c["vol_ratio_15_90"] < 1.65)
            & (c["jump_proxy"] < 2.35)
            & (np.abs(trend_anchor) < 0.0010)
        )
        trend_regime = (
            (c["adx14"] > 21.0)
            & (c["chop14"] < 56.0)
            & (c["vol_z"] < 2.15)
            & (c["jump_proxy"] < 2.70)
        )
        # Hybrid edge: (1) mean-reversion pressure in range, (2) continuation pressure in trend.
        mr_edge = (
            (-0.72 * c["bb_z"])
            + (-0.018 * (c["rsi14"] - 50.0))
            + (-160.0 * c["ret_1"])
            + (-105.0 * c["mom_3"])
            + (-0.20 * c["flow_impulse"])
        )
        trend_edge = (
            (1100.0 * c["ret_regime"])
            + (850.0 * c["trend_long"])
            + (550.0 * c["trend_strength"])
            + (0.35 * c["flow_impulse"])
        )
        long_range = range_regime & (mr_edge > 0.55) & (c["ret_1"] < 0.0018) & (trend_anchor > -0.0009)
        short_range = range_regime & (mr_edge < -0.55) & (c["ret_1"] > -0.0018) & (trend_anchor < 0.0009)
        long_trend = trend_regime & (trend_edge > 0.35) & (c["ret_1"] < 0.0025)
        short_trend = trend_regime & (trend_edge < -0.35) & (c["ret_1"] > -0.0025)
        long_gate = (long_range | long_trend) & (~((c["ret_1"] < -0.0024) & (c["vol_z"] > 1.5)))
        short_gate = (short_range | short_trend) & (~((c["ret_1"] > 0.0024) & (c["vol_z"] > 1.5)))
        return long_gate, short_gate

    if entry_method == "paper_global_diversity_combo_2024_2026":
        trend_anchor = c["trend_strength"] + 1.10 * c["trend_long"] + 0.85 * c["trend_macro"] + c["ret_regime"]
        strong_up = (
            (trend_anchor > 0.00035)
            & (c["trend_persistence_96"] > 0.12)
            & (c["adx14"] > 22.0)
            & (c["chop14"] < 56.0)
        )
        strong_dn = (
            (trend_anchor < -0.00035)
            & (c["trend_persistence_96"] < -0.12)
            & (c["adx14"] > 22.0)
            & (c["chop14"] < 56.0)
        )
        trending = (c["adx14"] > 20.0) & (c["chop14"] < 57.0)
        ranging = (c["adx14"] < 18.0) | (c["chop14"] > 60.0)
        calm = (c["vol_z"] < 1.95) & (c["vol_ratio_15_90"] < 1.70) & (c["jump_proxy"] < 2.45)

        long_votes = (
            (c["mom_3"] > 0.0).astype(np.int8)
            + (c["mom_10"] > 0.0).astype(np.int8)
            + (c["trend_strength"] > 0.0).astype(np.int8)
            + (c["ema_20_200"] > 0.0).astype(np.int8)
            + (c["rsi14"] > 50.0).astype(np.int8)
            + (c["bb_z"] > -0.80).astype(np.int8)
        )
        short_votes = (
            (c["mom_3"] < 0.0).astype(np.int8)
            + (c["mom_10"] < 0.0).astype(np.int8)
            + (c["trend_strength"] < 0.0).astype(np.int8)
            + (c["ema_20_200"] < 0.0).astype(np.int8)
            + (c["rsi14"] < 50.0).astype(np.int8)
            + (c["bb_z"] < 0.80).astype(np.int8)
        )
        causal_up = (c["ret_1"] > 0.0) & (c["mom_3"] > 0.0) & (c["ret_regime"] > -0.00015)
        causal_dn = (c["ret_1"] < 0.0) & (c["mom_3"] < 0.0) & (c["ret_regime"] < 0.00015)
        extrema_long = (c["bb_z"] < -1.10) & (c["rsi14"] < 43.0) & (np.abs(c["ret_1"]) < 0.0023)
        extrema_short = (c["bb_z"] > 1.10) & (c["rsi14"] > 57.0) & (np.abs(c["ret_1"]) < 0.0023)

        long_trend = trending & calm & causal_up & (long_votes >= 4)
        short_trend = trending & calm & causal_dn & (short_votes >= 4)
        long_range = ranging & calm & extrema_long & (trend_anchor > -0.0009)
        short_range = ranging & calm & extrema_short & (trend_anchor < 0.0009)

        long_gate = (long_trend | long_range) & (~strong_dn)
        short_gate = (short_trend | short_range) & (~strong_up)
        return long_gate, short_gate

    if entry_method == "paper_dynamic_grid":
        trend_anchor = c["trend_strength"] + 1.00 * c["trend_long"] + 0.75 * c["trend_macro"] + c["ret_regime"]
        ranging = ((c["adx14"] < 18.0) | (c["chop14"] > 60.0)) & (np.abs(trend_anchor) < 0.0009)
        calm = (c["vol_z"] < 2.0) & (c["jump_proxy"] < 2.5)
        long_gate = (
            ranging
            & calm
            & (c["bb_z"] < -1.15)
            & (c["rsi14"] < 45.0)
            & (c["ret_1"] < 0.0)
            & (c["mom_3"] <= 0.0008)
        )
        short_gate = (
            ranging
            & calm
            & (c["bb_z"] > 1.15)
            & (c["rsi14"] > 55.0)
            & (c["ret_1"] > 0.0)
            & (c["mom_3"] >= -0.0008)
        )
        return long_gate, short_gate

    if entry_method == "paper_ru_ml_ma":
        trend_up = (c["trend_strength"] > 0.0) & (c["trend_long"] > -0.0002)
        trend_dn = (c["trend_strength"] < 0.0) & (c["trend_long"] < 0.0002)
        calm = (c["vol_z"] < 2.0) & (c["jump_proxy"] < 2.7)
        long_gate = calm & trend_up & (c["mom_10"] > 0.0) & (c["rsi14"] > 46.0)
        short_gate = calm & trend_dn & (c["mom_10"] < 0.0) & (c["rsi14"] < 54.0)
        return long_gate, short_gate

    return all_true, all_true
