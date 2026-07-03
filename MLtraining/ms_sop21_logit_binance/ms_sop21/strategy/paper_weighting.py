from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Tuple


STRATEGY_KEYS = {
    "explainable_microstructure_2602_00776": "micro",
    "nn_trading_1007_s00500_025_10980_7": "nn",
    "lasso_factor_1016_s0275531926000255": "lasso",
}


def _score_row(row: dict) -> float:
    sharpe = float(row.get("sharpe", 0.0))
    total_return = float(row.get("total_return", 0.0))
    profit_factor = float(row.get("profit_factor", 0.0))
    drawdown = abs(float(row.get("max_drawdown", 0.0)))
    # Risk-adjusted objective with mild drawdown penalty.
    return max(sharpe, 0.0) * max(total_return, 0.0) * max(profit_factor, 0.1) / (1.0 + drawdown)


def _normalize_with_floor(scores: Dict[str, float], floor: float) -> Dict[str, float]:
    keys = ("micro", "nn", "lasso")
    floor = max(0.0, min(float(floor), 0.30))
    usable = {k: max(0.0, float(scores.get(k, 0.0))) for k in keys}
    total = sum(usable.values())
    if total <= 1e-12:
        return {"micro": 0.33, "nn": 0.33, "lasso": 0.34}

    base_budget = max(0.0, 1.0 - floor * len(keys))
    weighted = {k: floor + (usable[k] / total) * base_budget for k in keys}
    norm = sum(weighted.values())
    return {k: weighted[k] / norm for k in keys}


def resolve_paper_strategy_weights(
    *,
    project_root: Path,
    allow_auto: bool,
    min_weight_floor: float,
    summary_path_override: str = "",
    fallback_weights: Tuple[float, float, float] = (0.45, 0.30, 0.25),
) -> dict:
    micro_fallback, nn_fallback, lasso_fallback = fallback_weights
    static = {
        "micro": float(micro_fallback),
        "nn": float(nn_fallback),
        "lasso": float(lasso_fallback),
    }

    if not allow_auto:
        return {
            "weights": static,
            "source": "config_static",
            "meta": {"auto_enabled": False},
        }

    summary_path = Path(summary_path_override).expanduser() if summary_path_override else (
        project_root.parents[1] / "Backtesting" / "results" / "latest_quality_trade_summary.json"
    )
    if not summary_path.is_absolute():
        summary_path = (project_root / summary_path).resolve()
    if not summary_path.exists():
        return {
            "weights": static,
            "source": "config_static_missing_summary",
            "meta": {"summary_path": str(summary_path)},
        }

    try:
        payload = json.loads(summary_path.read_text(encoding="utf-8"))
    except Exception:
        return {
            "weights": static,
            "source": "config_static_parse_error",
            "meta": {"summary_path": str(summary_path)},
        }

    rows = payload.get("rows", [])
    if not isinstance(rows, list) or not rows:
        return {
            "weights": static,
            "source": "config_static_empty_rows",
            "meta": {"summary_path": str(summary_path)},
        }

    raw_scores = {"micro": 0.0, "nn": 0.0, "lasso": 0.0}
    chosen_rows: Dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("strategy", ""))
        key = STRATEGY_KEYS.get(name)
        if key is None:
            continue
        sc = _score_row(row)
        if sc > raw_scores[key]:
            raw_scores[key] = sc
            chosen_rows[key] = row

    if max(raw_scores.values()) <= 1e-12:
        return {
            "weights": static,
            "source": "config_static_zero_scores",
            "meta": {"summary_path": str(summary_path)},
        }

    weights = _normalize_with_floor(raw_scores, floor=min_weight_floor)
    leader = max(raw_scores.items(), key=lambda kv: kv[1])[0]
    return {
        "weights": weights,
        "source": "backtest_auto",
        "meta": {
            "summary_path": str(summary_path),
            "raw_scores": raw_scores,
            "leader": leader,
            "rows": chosen_rows,
        },
    }
