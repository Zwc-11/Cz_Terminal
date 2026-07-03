from __future__ import annotations

from typing import Any, Dict


def classify_loss_reason(
    trade: Dict[str, Any],
    *,
    volatility_bps: float = 0.0,
    toxicity_score: float = 0.0,
) -> str:
    pnl = float(trade.get("pnl", 0.0) or 0.0)
    if pnl >= 0:
        return "not_loss"

    entry = float(trade.get("entry_price", 0.0) or 0.0)
    exit_price = float(trade.get("exit_price", 0.0) or 0.0)
    duration_min = float(trade.get("duration_min", 0.0) or 0.0)
    score_abs = float(trade.get("entry_score_abs", 0.0) or 0.0)
    mae = float(trade.get("mae_log_return", 0.0) or 0.0)
    mfe = float(trade.get("mfe_log_return", 0.0) or 0.0)

    move_bps = 0.0
    if entry > 0 and exit_price > 0:
        move_bps = abs(exit_price - entry) / entry * 10_000.0

    if toxicity_score >= 1.2:
        return "toxic_flow_adverse_selection"
    if volatility_bps >= 140.0 and move_bps >= 35.0:
        return "volatility_regime_break"
    if duration_min >= 25.0 and pnl < 0:
        return "overheld_position"
    if score_abs <= 0.25:
        return "weak_signal_entry"
    if mae < -0.003 and abs(mae) > abs(mfe) * 1.25:
        return "adverse_move_after_entry"
    if move_bps >= 50.0:
        return "slippage_or_impact_tail"
    return "model_miss_or_regime_shift"
