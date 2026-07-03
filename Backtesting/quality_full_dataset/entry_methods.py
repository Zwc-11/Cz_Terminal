from __future__ import annotations

from .module_support import inject
from . import shared as _shared
from . import features as _features

inject(globals(), _shared, _features)
def _default_entry_methods_for_score_kind(score_kind: str) -> List[str]:
    if score_kind == "micro":
        return [
            "baseline_score",
            "paper_2602_ofi_regime",
            "paper_swing_cn_trend_timing",
            "paper_scalp_jp_causal_ofi",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
        ]
    if score_kind == "micro_v2":
        return [
            "baseline_score",
            "paper_2602_ofi_regime",
            "paper_swing_cn_trend_timing",
            "paper_scalp_jp_causal_ofi",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
        ]
    if score_kind == "nn":
        return [
            "baseline_score",
            "paper_soft_nn_confidence",
            "paper_swing_tr_rsi_sma_rf",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    if score_kind == "nn_v2":
        return [
            "baseline_score",
            "paper_soft_nn_confidence",
            "paper_swing_tr_rsi_sma_rf",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    return ["baseline_score"]


def _all_entry_methods_for_score_kind(score_kind: str) -> List[str]:
    if score_kind == "micro":
        return [
            "baseline_score",
            "paper_2602_ofi_regime",
            "paper_vpin_toxicity_filter",
            "paper_causal_impulse",
            "paper_swing_cn_trend_timing",
            "paper_scalp_jp_causal_ofi",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    if score_kind == "micro_v2":
        return [
            "baseline_score",
            "paper_2602_ofi_regime",
            "paper_vpin_toxicity_filter",
            "paper_causal_impulse",
            "paper_swing_cn_trend_timing",
            "paper_scalp_jp_causal_ofi",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    if score_kind == "nn":
        return [
            "baseline_score",
            "paper_soft_nn_confidence",
            "paper_lasso_factor_regime",
            "paper_rf_intraday_prob",
            "paper_onchain_lstm_regime",
            "paper_swing_tr_rsi_sma_rf",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    if score_kind == "nn_v2":
        return [
            "baseline_score",
            "paper_soft_nn_confidence",
            "paper_lasso_factor_regime",
            "paper_rf_intraday_prob",
            "paper_onchain_lstm_regime",
            "paper_swing_tr_rsi_sma_rf",
            "paper_intraday_rf_br",
            "paper_macro_trend_follow",
            "paper_adaptive_trend_follow",
            "paper_entropy_regime_blend",
            "paper_global_diversity_combo_2024_2026",
            "paper_dynamic_grid",
            "paper_ru_ml_ma",
        ]
    return ["baseline_score"]


def _direction_candidates_for_score_kind(score_kind: str) -> List[float]:
    if score_kind in {"micro", "nn", "micro_v2", "nn_v2"}:
        return [1.0]
    return [1.0, -1.0]


def _risk_overlay_profiles_for_score_kind(score_kind: str) -> List[Dict[str, Any]]:
    base_profiles = [
        {"name": "none"},
        {
            "name": "vol_dd_balanced",
            "vol_target": 0.00145,
            "vol_lookback": 60,
            "max_scale": 1.0,
            "dd_soft": 0.09,
            "dd_hard": 0.17,
            "dd_throttle": 0.58,
            "restart_buffer": 0.02,
            "loss_streak_limit": 3,
            "loss_streak_scale": 0.62,
        },
        {
            "name": "dd_strict_restart",
            "vol_target": 0.00125,
            "vol_lookback": 60,
            "max_scale": 1.0,
            "dd_soft": 0.07,
            "dd_hard": 0.13,
            "dd_throttle": 0.48,
            "restart_buffer": 0.02,
            "loss_streak_limit": 2,
            "loss_streak_scale": 0.55,
        },
        {
            "name": "shock_guard",
            "vol_target": 0.00110,
            "vol_lookback": 75,
            "max_scale": 0.95,
            "dd_soft": 0.06,
            "dd_hard": 0.11,
            "dd_throttle": 0.42,
            "restart_buffer": 0.015,
            "loss_streak_limit": 2,
            "loss_streak_scale": 0.50,
        },
        {
            "name": "tfin_guard",
            "vol_target": 0.00120,
            "vol_lookback": 90,
            "max_scale": 0.90,
            "dd_soft": 0.055,
            "dd_hard": 0.10,
            "dd_throttle": 0.40,
            "restart_buffer": 0.015,
            "loss_streak_limit": 2,
            "loss_streak_scale": 0.50,
        },
        {
            "name": "vol_soft",
            "vol_target": 0.00165,
            "vol_lookback": 45,
            "max_scale": 1.0,
            "dd_soft": 0.11,
            "dd_hard": 0.20,
            "dd_throttle": 0.70,
            "restart_buffer": 0.025,
            "loss_streak_limit": 4,
            "loss_streak_scale": 0.70,
        },
        {
            "name": "tail_guard_v2",
            "vol_target": 0.00100,
            "vol_lookback": 110,
            "max_scale": 0.85,
            "dd_soft": 0.045,
            "dd_hard": 0.085,
            "dd_throttle": 0.30,
            "restart_buffer": 0.012,
            "loss_streak_limit": 2,
            "loss_streak_scale": 0.42,
        },
    ]
    if score_kind == "micro":
        return base_profiles[:3]
    if score_kind == "micro_v2":
        return base_profiles[:3]
    if score_kind == "nn":
        return base_profiles
    if score_kind == "nn_v2":
        return base_profiles
    return [{"name": "none"}]
