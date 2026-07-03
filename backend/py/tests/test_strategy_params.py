from pathlib import Path

from fastapi.testclient import TestClient

from bmxbt.api import app
from .sample_data import ensure_sample_data


def _configure_sample_roots(monkeypatch) -> None:
    root = Path(__file__).resolve().parents[3] / "data" / "sample"
    ensure_sample_data(root)
    monkeypatch.setenv("DATA_ROOT", str(root))
    monkeypatch.setenv("BMXBT_CACHE_ROOT", str(root / "cache"))
    monkeypatch.setenv("BMXBT_LAKE_ROOT", str(root / "lake"))


def test_parse_param_spec_basic() -> None:
    client = TestClient(app)
    source = """
# @param fast_period int default=20 sweep=10,20,30
# @param use_ema bool default=false sweep=true,false
"""
    response = client.post("/api/strategy/params", json={"language": "python", "code": source})
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    params = data.get("params", [])
    assert [param["name"] for param in params] == ["fast_period", "use_ema"]
    assert params[0]["type"] == "int"
    assert params[0]["default"] == 20
    assert params[0]["sweep"] == [10, 20, 30]
    assert params[1]["type"] == "bool"
    assert params[1]["default"] is False
    assert params[1]["sweep"] == [True, False]


def test_parse_param_spec_range_linspace() -> None:
    client = TestClient(app)
    source = """
# @param lookback int default=14 sweep=range(10,31,10)
# @param atr_mult float default=1.5 sweep=linspace(0.5,2.0,4)
"""
    response = client.post("/api/strategy/params", json={"language": "python", "code": source})
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    params = data.get("params", [])
    assert params[0]["sweep"] == [10, 20, 30]
    assert params[1]["sweep"] == [0.5, 1.0, 1.5, 2.0]


def test_optimize_grid_surface(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.post(
        "/api/optimize/grid",
        json={
            "strategy_source": "# dummy",
            "language": "python",
            "dataset": {
                "symbol": "BTCUSDT",
                "start": "2025-11-01",
                "end": "2025-11-02",
                "timeframe": "5m",
            },
            "metric": "sharpe",
            "params": [
                {"name": "fast_period", "values": [10, 20]},
                {"name": "slow_period", "values": [50, 80]},
            ],
            "axis": {"x": "fast_period", "y": "slow_period"},
            "include_surface": True,
            "engine_mode": "fast",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    assert len(data.get("runs", [])) == 4
    surface = data.get("surface")
    assert surface is not None
    assert surface["axis"]["x"] == "fast_period"
    assert surface["axis"]["y"] == "slow_period"
