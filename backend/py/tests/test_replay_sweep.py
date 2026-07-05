"""Arbitrary user-strategy sweep end-to-end (AUDIT.md Phase 10 Stage 4 acceptance).

Unlike the MA-template /runs/sweep, /sweep/run executes the user's OWN strategy
source across the parameter grid.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from bmxbt.api import app
from .sample_data import ensure_sample_data

# A user strategy (not the MA template) whose behaviour depends on a swept param.
_USER_STRATEGY = """
def on_bar(bar, market, portfolio, orders):
    if bar["close"] > threshold and portfolio.position.qty <= 0:
        orders.buy_market(1.0)
    elif bar["close"] <= threshold and portfolio.position.qty > 0:
        orders.sell_market(1.0)
"""


def _configure(monkeypatch) -> None:
    root = Path(__file__).resolve().parents[3] / "data" / "sample"
    ensure_sample_data(root)
    monkeypatch.setenv("DATA_ROOT", str(root))
    monkeypatch.setenv("BMXBT_CACHE_ROOT", str(root / "cache"))
    monkeypatch.setenv("BMXBT_LAKE_ROOT", str(root / "lake"))


def test_sweep_run_executes_user_strategy(monkeypatch) -> None:
    _configure(monkeypatch)
    client = TestClient(app)
    payload = {
        "strategy_source": _USER_STRATEGY,
        "language": "python",
        "dataset": {"symbol": "BTCUSDT", "timeframe": "5m", "start": "2025-11-01", "end": "2025-11-02"},
        "params": [{"name": "threshold", "values": [35000, 35200]}],
        "mode": "bars",
        "bar_interval": "5m",
        "fees_bps": 2,
    }
    resp = client.post("/sweep/run", json=payload)
    assert resp.status_code == 200

    lines = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    types = {line["type"] for line in lines}
    assert "meta" in types
    assert "complete" in types

    combos = []
    for line in lines:
        if line["type"] == "batch":
            combos.extend(line["runs"])
    # Both grid points ran the user's strategy (not the MA template).
    swept = [row for row in combos if "threshold" in row and "error" not in row]
    assert len(swept) == 2
    assert sorted(row["threshold"] for row in swept) == [35000, 35200]
    for row in swept:
        assert "sharpe" in row  # metrics produced by the user strategy run

    # The sweep reports parameter-space robustness, not just the in-sample best.
    complete = next(line for line in lines if line["type"] == "complete")
    assert "most_robust" in complete
    if complete["most_robust"] is not None:
        assert "threshold" in complete["most_robust"]
        assert "robust_sharpe" in complete["most_robust"]
