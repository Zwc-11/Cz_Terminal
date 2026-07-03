from __future__ import annotations

from .module_support import inject
from . import shared as _shared
from . import features as _features
from . import entry_methods as _entry_methods

inject(globals(), _shared, _features, _entry_methods)
def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))


def _score_microstructure(feat: pd.DataFrame) -> Tuple[np.ndarray, Dict[str, Any]]:
    ret_1 = feat["ret_1"].to_numpy(dtype=float)
    trend_strength = feat["trend_strength"].to_numpy(dtype=float)
    trend_long = feat["trend_long"].to_numpy(dtype=float)
    mom_3 = feat["mom_3"].to_numpy(dtype=float)
    mom_5 = feat["mom_5"].to_numpy(dtype=float)
    mom_30 = feat["mom_30"].to_numpy(dtype=float)
    mom_60 = feat["mom_60"].to_numpy(dtype=float)
    mom_120 = feat["mom_120"].to_numpy(dtype=float)
    vol_z = feat["vol_z"].to_numpy(dtype=float)
    volume_z = feat["volume_z"].to_numpy(dtype=float)
    volmom = feat["volmom"].to_numpy(dtype=float)
    range_pct = feat["range_pct"].to_numpy(dtype=float)
    bb_z = feat["bb_z"].to_numpy(dtype=float)
    trend_tstat = feat["trend_tstat"].to_numpy(dtype=float)
    vol_ratio_15_90 = feat["vol_ratio_15_90"].to_numpy(dtype=float)
    ret_regime = feat["ret_regime"].to_numpy(dtype=float)

    # Regime-consistent nonlinear trend/flow signal.
    trend_sig = np.tanh(
        (3.1 * trend_strength + 1.9 * trend_long + 1.8 * mom_3 + 0.6 * mom_5 + 0.5 * ret_regime) * 250.0
    )

    # Medium-horizon swing expert (persistent regime continuation).
    swing_sig = np.tanh(
        (
            1.5 * trend_long
            + 1.35 * mom_30
            + 1.00 * mom_60
            + 0.65 * mom_120
            + 0.30 * trend_tstat
            + 220.0 * ret_regime
        )
        * 170.0
    )

    # Short-horizon scalp expert (impulse + flow confirmation).
    scalp_sig = np.tanh((0.9 * ret_1 + 1.0 * mom_3 + 0.35 * mom_5 + 0.40 * volmom + 0.16 * volume_z - 0.22 * bb_z) * 6.0)

    # Volatility/jump quality attenuation (bounded in [0,1]).
    quality = np.clip(
        1.0
        - 0.18 * np.maximum(vol_z - 0.6, 0.0)
        - 0.22 * np.maximum(vol_ratio_15_90 - 1.45, 0.0)
        - 0.26 * np.maximum(np.abs(ret_1) * 900.0 - 1.25, 0.0)
        - 0.08 * np.maximum(range_pct * 230.0 - 0.9, 0.0),
        0.0,
        1.0,
    )

    swing_logit = 1.8 * (np.abs(trend_long) * 220.0) + 0.35 * np.abs(trend_tstat) - 0.9 * np.maximum(
        vol_ratio_15_90 - 1.35, 0.0
    )
    swing_prob = 1.0 / (1.0 + np.exp(-swing_logit))
    scalp_prob = np.clip((1.0 - swing_prob) + 0.15 * np.maximum(1.25 - vol_ratio_15_90, 0.0), 0.0, 1.0)

    score = (0.54 * trend_sig + 0.28 * swing_prob * swing_sig + 0.18 * scalp_prob * scalp_sig) * quality
    # Hard directional consistency gate to reduce counter-trend entries.
    score = np.where(np.sign(score) != np.sign(trend_strength + trend_long + ret_regime), 0.0, score)

    meta = {
        "score_formula": "mixture(trend_sig, swing_sig, scalp_sig) * quality with directional consistency gate",
        "components": {
            "trend_sig": "tanh((3.1*trend_strength + 1.9*trend_long + 1.8*mom_3 + 0.6*mom_5 + 0.5*ret_regime)*250)",
            "swing_sig": "tanh((1.5*trend_long + 1.35*mom_30 + 1.00*mom_60 + 0.65*mom_120 + 0.30*trend_tstat + 220*ret_regime)*170)",
            "scalp_sig": "tanh((0.9*ret_1 + 1.0*mom_3 + 0.35*mom_5 + 0.40*volmom + 0.16*volume_z - 0.22*bb_z)*6)",
            "quality": "clip(1 - 0.18*max(vol_z-0.6,0) - 0.22*max(vol_ratio_15_90-1.45,0) - 0.26*max(|ret_1|*900-1.25,0) - 0.08*max(range_pct*230-0.9,0), 0, 1)",
            "consistency_gate": "if sign(score) != sign(trend_strength + trend_long + ret_regime) => score=0",
        },
    }
    return score.astype(float), meta


def _score_microstructure_research_v2(feat: pd.DataFrame) -> Tuple[np.ndarray, Dict[str, Any]]:
    score, base_meta = _score_microstructure(feat)
    meta = {
        "score_formula": "research_v2_micro: baseline micro score engine with research-v2 execution/risk stack",
        "base_score_meta": base_meta,
    }
    return score.astype(float), meta


def _score_nn_style(feat: pd.DataFrame) -> Tuple[np.ndarray, Dict[str, Any]]:
    ema_20_200 = feat["ema_20_200"].to_numpy(dtype=float)
    trend_strength = feat["trend_strength"].to_numpy(dtype=float)
    trend_long = feat["trend_long"].to_numpy(dtype=float)
    trend_macro = feat["trend_macro"].to_numpy(dtype=float)
    mom_3 = feat["mom_3"].to_numpy(dtype=float)
    mom_5 = feat["mom_5"].to_numpy(dtype=float)
    mom_10 = feat["mom_10"].to_numpy(dtype=float)
    mom_30 = feat["mom_30"].to_numpy(dtype=float)
    mom_60 = feat["mom_60"].to_numpy(dtype=float)
    mom_120 = feat["mom_120"].to_numpy(dtype=float)
    mom_240 = feat["mom_240"].to_numpy(dtype=float)
    mom_480 = feat["mom_480"].to_numpy(dtype=float)
    body_pct = feat["body_pct"].to_numpy(dtype=float)
    rsi14 = feat["rsi14"].to_numpy(dtype=float)
    bb_z = feat["bb_z"].to_numpy(dtype=float)
    vol_z = feat["vol_z"].to_numpy(dtype=float)
    volume_z = feat["volume_z"].to_numpy(dtype=float)
    volmom = feat["volmom"].to_numpy(dtype=float)
    range_pct = feat["range_pct"].to_numpy(dtype=float)
    ret_1 = feat["ret_1"].to_numpy(dtype=float)
    trend_tstat = feat["trend_tstat"].to_numpy(dtype=float)
    vol_ratio_15_90 = feat["vol_ratio_15_90"].to_numpy(dtype=float)
    ret_regime = feat["ret_regime"].to_numpy(dtype=float)

    # Trend expert (pattern-following in stable regimes).
    trend_expert = np.tanh(
        (
            2.7 * ema_20_200
            + 2.0 * trend_long
            + 1.3 * trend_macro
            + 1.2 * trend_strength
            + 1.4 * mom_10
            + 0.9 * mom_30
            + 0.6 * mom_60
            + 0.55 * ret_regime
            + 0.25 * trend_tstat
            + 0.2 * body_pct
        )
        * 220.0
    )
    # Reversion expert (bounded oscillator behavior in choppy regimes).
    reversion_expert = np.tanh((-0.8 * bb_z - 0.018 * (rsi14 - 50.0) - 0.20 * mom_3) * 4.0)
    stat_expert = np.tanh((1.0 * trend_tstat + 170.0 * ret_regime + 0.30 * volmom) * 0.55)
    swing_expert = np.tanh(
        (
            1.2 * trend_long
            + 0.9 * trend_macro
            + 1.00 * mom_30
            + 0.95 * mom_60
            + 0.75 * mom_120
            + 0.45 * mom_240
            + 0.22 * mom_480
            + 0.25 * trend_tstat
            + 140.0 * ret_regime
        )
        * 155.0
    )
    scalp_expert = np.tanh((0.70 * ret_1 + 0.80 * mom_3 + 0.40 * body_pct + 0.45 * volmom + 0.18 * volume_z - 0.20 * bb_z) * 6.0)

    trend_abs = np.abs(trend_long) * 220.0
    macro_abs = np.abs(trend_macro) * 220.0
    vol_regime_penalty = np.maximum(vol_z - 1.35, 0.0) + 0.7 * np.maximum(vol_ratio_15_90 - 1.30, 0.0)
    regime_logit = 3.4 * trend_abs + 1.2 * macro_abs + 0.60 * np.abs(trend_tstat) + 0.25 * np.abs(mom_60 * 180.0) - 1.20 * vol_regime_penalty
    regime_trend_prob = 1.0 / (1.0 + np.exp(-regime_logit))
    scalp_prob = np.clip((1.0 - regime_trend_prob) + 0.10 * np.maximum(1.20 - vol_ratio_15_90, 0.0), 0.0, 1.0)

    quality = np.clip(
        1.0
        - 0.16 * np.maximum(vol_z - 0.7, 0.0)
        - 0.16 * np.maximum(vol_ratio_15_90 - 1.55, 0.0)
        - 0.22 * np.maximum(np.abs(ret_1) * 850.0 - 1.15, 0.0)
        - 0.08 * np.maximum(range_pct * 230.0 - 0.85, 0.0),
        0.0,
        1.0,
    )
    edge = np.maximum(np.abs(trend_expert), np.maximum(np.abs(swing_expert), np.abs(stat_expert)))
    edge_gate = 1.0 / (1.0 + np.exp(-(edge - 0.22) * 8.0))

    score = (
        0.62 * regime_trend_prob * trend_expert
        + 0.22 * swing_expert
        + (1.0 - regime_trend_prob) * (0.38 * reversion_expert + 0.24 * scalp_prob * scalp_expert)
        + 0.16 * stat_expert
    ) * quality * edge_gate

    # In strong trend regimes, suppress counter-trend signals.
    score = np.where(
        (regime_trend_prob > 0.52)
        & (np.sign(score) != np.sign(ema_20_200 + trend_long + 0.8 * trend_macro + ret_regime)),
        0.0,
        score,
    )

    meta = {
        "score_formula": "trend_persistent_mixture(trend_expert, swing_expert, reversion_expert, scalp_expert, stat_expert) * quality * edge_gate with trend-regime gate",
        "components": {
            "trend_expert": "tanh((2.7*ema_20_200 + 2.0*trend_long + 1.3*trend_macro + 1.2*trend_strength + 1.4*mom_10 + 0.9*mom_30 + 0.6*mom_60 + 0.55*ret_regime + 0.25*trend_tstat + 0.2*body_pct)*220)",
            "reversion_expert": "tanh((-0.8*bb_z - 0.018*(rsi14-50) - 0.20*mom_3)*4)",
            "stat_expert": "tanh((1.0*trend_tstat + 170*ret_regime + 0.30*volmom)*0.55)",
            "swing_expert": "tanh((1.2*trend_long + 0.9*trend_macro + 1.00*mom_30 + 0.95*mom_60 + 0.75*mom_120 + 0.45*mom_240 + 0.22*mom_480 + 0.25*trend_tstat + 140*ret_regime)*155)",
            "scalp_expert": "tanh((0.70*ret_1 + 0.80*mom_3 + 0.40*body_pct + 0.45*volmom + 0.18*volume_z - 0.20*bb_z)*6)",
            "regime_trend_prob": "sigmoid(3.4*|trend_long|*220 + 1.2*|trend_macro|*220 + 0.60*|trend_tstat| + 0.25*|mom_60*180| - 1.20*(max(vol_z-1.35,0) + 0.7*max(vol_ratio_15_90-1.30,0)))",
            "quality": "clip(1 - 0.16*max(vol_z-0.7,0) - 0.16*max(vol_ratio_15_90-1.55,0) - 0.22*max(|ret_1|*850-1.15,0) - 0.08*max(range_pct*230-0.85,0), 0, 1)",
            "edge_gate": "sigmoid((max(|trend_expert|,|swing_expert|,|stat_expert|)-0.22)*8)",
        },
    }
    return score.astype(float), meta


def _score_nn_style_research_v2(feat: pd.DataFrame) -> Tuple[np.ndarray, Dict[str, Any]]:
    score, base_meta = _score_nn_style(feat)
    meta = {
        "score_formula": "research_v2_nn: baseline NN score engine with research-v2 execution/risk stack",
        "base_score_meta": base_meta,
    }
    return score.astype(float), meta


def _lasso_factor_frame(feat: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "MKT": feat["ret_1"],
            "MOM3": feat["mom_3"],
            "MOM10": feat["mom_10"],
            "REV1": -feat["ret_1"],
            "VOL6": feat["ret_1"].rolling(6).std().fillna(0.0),
            "VOL24": feat["ret_1"].rolling(24).std().fillna(0.0),
            "VOLMOM": feat["volmom"],
            "RANGE": feat["range_pct"],
            "AMIHUD": feat["amihud"],
            "BBZ": feat["bb_z"],
            "TREND": feat["trend_long"],
        }
    ).replace([np.inf, -np.inf], 0.0).fillna(0.0)


def _score_lasso_factor(feat: pd.DataFrame) -> Tuple[np.ndarray, Dict[str, Any]]:
    from sklearn.linear_model import LassoCV
    from sklearn.preprocessing import StandardScaler

    factors = _lasso_factor_frame(feat)

    y = feat["ret_fwd_1"].to_numpy(dtype=float)
    valid = factors.notnull().all(axis=1) & np.isfinite(y)
    if int(valid.sum()) < 200:
        raise ValueError("Insufficient rows for lasso factor scoring")

    X_all = factors.loc[valid].to_numpy(dtype=float)
    y_all = y[valid.to_numpy()]

    # Speed up CV on long minute datasets while preserving global prediction shape.
    if X_all.shape[0] > 25000:
        step = int(math.ceil(X_all.shape[0] / 25000))
        X_fit = X_all[::step]
        y_fit = y_all[::step]
    else:
        X_fit = X_all
        y_fit = y_all

    scaler = StandardScaler()
    Xs_fit = scaler.fit_transform(X_fit)
    model = LassoCV(cv=3, random_state=42, alphas=40, max_iter=5000)
    model.fit(Xs_fit, y_fit)

    pred = np.zeros(len(feat), dtype=float)
    pred[valid.to_numpy()] = model.predict(scaler.transform(X_all))

    nz_mask = np.abs(model.coef_) > 1e-10
    selected = {
        str(name): float(weight)
        for name, weight in zip(factors.columns, model.coef_)
        if abs(weight) > 1e-10
    }
    meta = {
        "lasso_alpha": float(model.alpha_),
        "cv_rows_used": int(X_fit.shape[0]),
        "full_rows_predicted": int(X_all.shape[0]),
        "selected_factor_count": int(nz_mask.sum()),
        "selected_factors": selected,
    }
    return pred, meta


def _score_lasso_factor_walkforward(
    feat: pd.DataFrame,
    *,
    day_keys: np.ndarray,
    days: List[str],
    lookback_days: int,
    min_train_days: int,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    from sklearn.linear_model import LassoCV
    from sklearn.preprocessing import StandardScaler

    factors = _lasso_factor_frame(feat)
    y = feat["ret_fwd_1"].to_numpy(dtype=float)
    valid_base = factors.notnull().all(axis=1).to_numpy() & np.isfinite(y)

    pred = np.zeros(len(feat), dtype=float)
    fit_logs: List[Dict[str, Any]] = []
    fitted_days = 0
    skipped_days = 0
    copied_days = 0
    last_model = None
    last_scaler = None
    last_meta: Dict[str, Any] = {}

    for day_idx, day in enumerate(days):
        day_mask = day_keys == day
        if not np.any(day_mask):
            continue
        day_valid = day_mask & valid_base

        if day_idx < int(min_train_days):
            skipped_days += 1
            fit_logs.append({"day": day, "skipped": True, "reason": "warmup"})
            continue

        train_start = max(0, day_idx - int(lookback_days))
        train_days = days[train_start:day_idx]
        train_mask = np.isin(day_keys, train_days) & valid_base
        if int(np.sum(train_mask)) < 300:
            if last_model is not None and np.any(day_valid):
                X_day = factors.loc[day_valid].to_numpy(dtype=float)
                pred[day_valid] = last_model.predict(last_scaler.transform(X_day))
                copied_days += 1
                fit_logs.append(
                    {
                        "day": day,
                        "skipped": False,
                        "reused_last_model": True,
                        "train_rows": int(np.sum(train_mask)),
                        "meta": last_meta,
                    }
                )
            else:
                skipped_days += 1
                fit_logs.append(
                    {
                        "day": day,
                        "skipped": True,
                        "reason": "insufficient_train_rows",
                        "train_rows": int(np.sum(train_mask)),
                    }
                )
            continue

        X_train_full = factors.loc[train_mask].to_numpy(dtype=float)
        y_train_full = y[train_mask]
        if X_train_full.shape[0] > 25_000:
            step = int(math.ceil(X_train_full.shape[0] / 25_000))
            X_fit = X_train_full[::step]
            y_fit = y_train_full[::step]
        else:
            X_fit = X_train_full
            y_fit = y_train_full

        scaler = StandardScaler()
        Xs_fit = scaler.fit_transform(X_fit)
        model = LassoCV(cv=3, random_state=42, alphas=40, max_iter=5000)
        model.fit(Xs_fit, y_fit)

        if np.any(day_valid):
            X_day = factors.loc[day_valid].to_numpy(dtype=float)
            pred[day_valid] = model.predict(scaler.transform(X_day))

        nz_mask = np.abs(model.coef_) > 1e-10
        selected = {
            str(name): float(weight)
            for name, weight in zip(factors.columns, model.coef_)
            if abs(weight) > 1e-10
        }
        model_meta = {
            "lasso_alpha": float(model.alpha_),
            "cv_rows_used": int(X_fit.shape[0]),
            "train_rows_full": int(X_train_full.shape[0]),
            "selected_factor_count": int(nz_mask.sum()),
            "selected_factors": selected,
        }
        fit_logs.append(
            {
                "day": day,
                "skipped": False,
                "reused_last_model": False,
                "train_rows": int(np.sum(train_mask)),
                "meta": model_meta,
            }
        )
        last_model = model
        last_scaler = scaler
        last_meta = model_meta
        fitted_days += 1

    meta = {
        "walkforward_lasso": True,
        "lookback_days": int(lookback_days),
        "min_train_days": int(min_train_days),
        "fitted_days": int(fitted_days),
        "reused_days": int(copied_days),
        "skipped_days": int(skipped_days),
        "day_fit_logs": fit_logs,
    }
    return pred, meta
