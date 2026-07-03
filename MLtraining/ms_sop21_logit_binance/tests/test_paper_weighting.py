from __future__ import annotations

import json
from pathlib import Path

from ms_sop21.strategy.paper_weighting import resolve_paper_strategy_weights


def test_resolve_auto_weights_prefers_best_scored_strategy(tmp_path: Path) -> None:
    summary = {
        "rows": [
            {
                "strategy": "explainable_microstructure_2602_00776",
                "sharpe": 1.0,
                "total_return": 0.1,
                "profit_factor": 1.1,
                "max_drawdown": -0.2,
            },
            {
                "strategy": "nn_trading_1007_s00500_025_10980_7",
                "sharpe": 2.0,
                "total_return": 0.3,
                "profit_factor": 1.2,
                "max_drawdown": -0.15,
            },
            {
                "strategy": "lasso_factor_1016_s0275531926000255",
                "sharpe": 0.8,
                "total_return": 0.05,
                "profit_factor": 1.05,
                "max_drawdown": -0.1,
            },
        ]
    }
    summary_path = tmp_path / "summary.json"
    summary_path.write_text(json.dumps(summary), encoding="utf-8")

    out = resolve_paper_strategy_weights(
        project_root=tmp_path,
        allow_auto=True,
        min_weight_floor=0.12,
        summary_path_override=str(summary_path),
    )

    assert out["source"] == "backtest_auto"
    weights = out["weights"]
    assert abs(sum(float(v) for v in weights.values()) - 1.0) < 1e-9
    assert weights["nn"] > weights["micro"]
    assert weights["nn"] > weights["lasso"]
    assert out["meta"]["leader"] == "nn"


def test_resolve_auto_weights_falls_back_when_summary_missing(tmp_path: Path) -> None:
    out = resolve_paper_strategy_weights(
        project_root=tmp_path,
        allow_auto=True,
        min_weight_floor=0.12,
        summary_path_override=str(tmp_path / "missing.json"),
        fallback_weights=(0.5, 0.3, 0.2),
    )
    assert out["source"] == "config_static_missing_summary"
    assert out["weights"] == {"micro": 0.5, "nn": 0.3, "lasso": 0.2}
