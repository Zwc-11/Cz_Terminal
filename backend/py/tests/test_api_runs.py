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


def test_market_bars_endpoint(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.get(
        "/market/bars",
        params={"symbol": "BTCUSDT", "tf": "5m", "start": "2025-11-01", "end": "2025-11-02"},
    )
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    assert "rows" in data
    assert data.get("count", 0) > 0


def test_backtest_run_and_blotter(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.post(
        "/runs",
        json={
            "symbol": "BTCUSDT",
            "start": "2025-11-01",
            "end": "2025-11-02",
            "tf": "5m",
            "fees_bps": 2,
            "slippage_model": "bps",
            "slippage_bps": 1,
            "execution_timing": "next_open",
        },
    )
    assert response.status_code == 200
    run_id = response.json().get("data", {}).get("run_id")
    assert run_id

    blotter_resp = client.get(f"/runs/{run_id}/blotter")
    assert blotter_resp.status_code == 200
    blotter = blotter_resp.json().get("data", {}).get("rows", [])
    assert isinstance(blotter, list)
    assert blotter
    sample = blotter[0]
    for key in ("ts", "side", "qty", "price", "fee", "position"):
        assert key in sample


def test_sweep_output(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.post(
        "/runs/sweep",
        json={
            "symbol": "BTCUSDT",
            "start": "2025-11-01",
            "end": "2025-11-05",
            "tf": "5m",
            "fees_bps": 2,
            "slippage_model": "bps",
            "slippage_bps": 1,
            "execution_timing": "next_open",
            "position_mode": "net",
            "strategy_name": "ma_crossover",
            "param_grid": {
                "fast_period": [10, 20],
                "slow_period": [50, 80]
            }
        },
    )
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    runs = data.get("runs", [])
    assert len(runs) == 4
    for row in runs:
        assert "run_id" in row
        assert "sharpe" in row
        assert "total_return" in row
        assert "max_drawdown" in row
        assert "profit_factor" in row
        assert "win_rate" in row
        assert "robust_sharpe" in row  # parameter-space robustness (Stage 4)
    assert "most_robust" in data
    # fee-stress is opt-in and off by default.
    assert "total_return_2x_fees" not in runs[0]


def test_sweep_fee_stress(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.post(
        "/runs/sweep",
        json={
            "symbol": "BTCUSDT",
            "start": "2025-11-01",
            "end": "2025-11-05",
            "tf": "5m",
            "fees_bps": 5,
            "slippage_model": "bps",
            "slippage_bps": 1,
            "execution_timing": "next_open",
            "position_mode": "net",
            "strategy_name": "ma_crossover",
            "param_grid": {"fast_period": [10, 20], "slow_period": [50, 80]},
            "fee_stress": True,
        },
    )
    assert response.status_code == 200
    runs = response.json()["data"]["runs"]
    assert len(runs) == 4
    for row in runs:
        assert "total_return_2x_fees" in row
        assert "fee_stress_delta" in row
        # delta = base_return - stressed_return; consistent to within rounding.
        assert abs((row["total_return"] - row["total_return_2x_fees"]) - row["fee_stress_delta"]) < 1e-3


def test_strategy_run_schema(monkeypatch) -> None:
    _configure_sample_roots(monkeypatch)
    client = TestClient(app)
    response = client.post(
        "/runs/strategy",
        json={
            "symbol": "BTCUSDT",
            "start": "2025-11-01",
            "end": "2025-11-10",
            "tf": "5m",
            "fees_bps": 2,
            "slippage_bps": 1,
            "strategy_name": "ma_crossover",
            "fast_period": 20,
            "slow_period": 50,
            "use_ema": False,
            "allow_short": True,
        },
    )
    assert response.status_code == 200
    payload = response.json()
    data = payload.get("data", {})
    assert data.get("run_id")
    assert "signals" in data
    assert "trades" in data
    assert "equity" in data
    assert "metrics" in data
