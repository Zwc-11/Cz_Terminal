"""Tests for the run artifact registry (AUDIT.md Phase 19 action #9)."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest
from fastapi.testclient import TestClient

from bmxbt.api import app
from bmxbt.artifacts import RunRegistry, compute_run_id, data_manifest_from_bars
from bmxbt.http.runtime import RUNS
from .sample_data import ensure_sample_data


# --------------------------------------------------------------------------- #
# Unit tests: content-hashed ids + on-disk registry
# --------------------------------------------------------------------------- #

def _bars(closes: list[float]) -> pl.DataFrame:
    return pl.DataFrame(
        {
            "bar_ts": [1000 * (i + 1) for i in range(len(closes))],
            "close": closes,
        }
    )


def test_run_id_is_deterministic_and_sensitive() -> None:
    params = {"fast_period": 10, "slow_period": 30}
    manifest = data_manifest_from_bars(_bars([1.0, 2.0, 3.0]), symbol="X", tf="5m", start="a", end="b")

    rid = compute_run_id("strategy", params, manifest)
    assert rid == compute_run_id("strategy", params, manifest)  # stable

    # Changing any component changes the id.
    assert rid != compute_run_id("backtest", params, manifest)
    assert rid != compute_run_id("strategy", {"fast_period": 11, "slow_period": 30}, manifest)
    other_data = data_manifest_from_bars(_bars([1.0, 2.0, 9.0]), symbol="X", tf="5m", start="a", end="b")
    assert rid != compute_run_id("strategy", params, other_data)


def test_data_manifest_hashes_content() -> None:
    a = data_manifest_from_bars(_bars([1.0, 2.0]), symbol="X", tf="5m", start="a", end="b")
    b = data_manifest_from_bars(_bars([1.0, 2.0]), symbol="X", tf="5m", start="a", end="b")
    c = data_manifest_from_bars(_bars([1.0, 3.0]), symbol="X", tf="5m", start="a", end="b")
    assert a["content_sha256"] == b["content_sha256"]
    assert a["content_sha256"] != c["content_sha256"]
    assert a["rows"] == 2


def test_save_load_roundtrip(tmp_path: Path) -> None:
    reg = RunRegistry(tmp_path / "runs")
    equity = pl.DataFrame({"ts": [1, 2, 3], "equity": [100.0, 101.0, 99.0]})
    trades = [{"ts_entry": 1, "ts_exit": 2, "side": "long", "pnl": 1.0}]
    metrics = {"sharpe": 1.23, "total_return": -1.0}

    reg.save(
        "abc123",
        kind="backtest",
        params={"fees_bps": 2.0},
        data_manifest={"symbol": "BTCUSDT", "tf": "5m"},
        metrics=metrics,
        equity=equity,
        trades=trades,
        positions=pl.DataFrame({"ts": [1, 2, 3], "position_qty": [0.0, 1.0, 0.0]}),
        blotter=[{"ts": 1, "side": "BUY"}],
    )

    assert reg.exists("abc123")
    loaded = reg.load("abc123")
    assert loaded is not None
    assert loaded["metrics"] == metrics
    assert loaded["trades"] == trades
    assert loaded["equity"].get_column("equity").to_list() == [100.0, 101.0, 99.0]
    assert loaded["config"]["params"] == {"fees_bps": 2.0}


def test_load_missing_returns_none(tmp_path: Path) -> None:
    reg = RunRegistry(tmp_path / "runs")
    assert reg.load("does-not-exist") is None
    assert reg.list_runs() == []


def test_incomplete_run_is_invisible(tmp_path: Path) -> None:
    # A directory without the config.yaml completion marker (e.g. a crash
    # mid-write) must not appear in list_runs or load.
    reg = RunRegistry(tmp_path / "runs")
    partial = reg.run_dir("partial")
    partial.mkdir(parents=True)
    (partial / "metrics.json").write_text("{}", encoding="utf-8")
    assert reg.load("partial") is None
    assert reg.list_runs() == []


def test_list_runs_sorted_newest_first(tmp_path: Path) -> None:
    reg = RunRegistry(tmp_path / "runs")
    common = dict(
        kind="backtest",
        params={},
        data_manifest={"symbol": "BTCUSDT", "tf": "5m"},
        metrics={"sharpe": 0.0},
        equity=pl.DataFrame({"ts": [1], "equity": [100.0]}),
        trades=[],
    )
    reg.save("older", created_at="2026-01-01T00:00:00+00:00", **common)
    reg.save("newer", created_at="2026-02-01T00:00:00+00:00", **common)
    ids = [row["run_id"] for row in reg.list_runs()]
    assert ids == ["newer", "older"]


def test_persistence_survives_new_registry_instance(tmp_path: Path) -> None:
    # Simulates a backend restart: a fresh RunRegistry over the same directory
    # must still see previously saved runs.
    RunRegistry(tmp_path / "runs").save(
        "persisted",
        kind="backtest",
        params={},
        data_manifest={"symbol": "BTCUSDT", "tf": "5m"},
        metrics={"sharpe": 2.0},
        equity=pl.DataFrame({"ts": [1], "equity": [100.0]}),
        trades=[],
    )
    fresh = RunRegistry(tmp_path / "runs")
    assert [row["run_id"] for row in fresh.list_runs()] == ["persisted"]
    assert fresh.load("persisted")["metrics"] == {"sharpe": 2.0}


# --------------------------------------------------------------------------- #
# API tests: runs survive "restart" and reruns are byte-deterministic
# --------------------------------------------------------------------------- #

def _configure(monkeypatch, tmp_path: Path) -> Path:
    """Point data_root at tmp_path (so runs are hermetic) while loading bars
    from the committed sample fixture."""
    sample_root = Path(__file__).resolve().parents[3] / "data" / "sample"
    ensure_sample_data(sample_root)
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("BMXBT_CACHE_ROOT", str(sample_root / "cache"))
    monkeypatch.setenv("BMXBT_LAKE_ROOT", str(sample_root / "lake"))
    RUNS.clear()
    return tmp_path


_RUN_BODY = {
    "symbol": "BTCUSDT",
    "start": "2025-11-01",
    "end": "2025-11-02",
    "tf": "5m",
    "fees_bps": 2,
    "slippage_model": "bps",
    "slippage_bps": 1,
    "execution_timing": "next_open",
}


def test_backtest_run_survives_restart(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    run_id = client.post("/runs", json=_RUN_BODY).json()["data"]["run_id"]
    assert run_id

    # Simulate a backend restart: the in-process cache is gone.
    RUNS.clear()

    listed = client.get("/runs").json()["data"]["runs"]
    assert any(row["run_id"] == run_id for row in listed)

    # Per-run endpoints reconstruct from disk.
    assert client.get(f"/runs/{run_id}/metrics").status_code == 200
    blotter = client.get(f"/runs/{run_id}/blotter").json()["data"]["rows"]
    assert blotter
    assert client.get(f"/runs/{run_id}/equity").status_code == 200
    assert client.get(f"/runs/{run_id}/trades").status_code == 200
    assert client.get(f"/runs/{run_id}/positions").status_code == 200


def test_rerun_same_config_same_id_identical_metrics(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)

    run_id_1 = client.post("/runs", json=_RUN_BODY).json()["data"]["run_id"]
    metrics_path = tmp_path / "runs" / run_id_1 / "metrics.json"
    bytes_1 = metrics_path.read_bytes()

    RUNS.clear()
    run_id_2 = client.post("/runs", json=_RUN_BODY).json()["data"]["run_id"]
    bytes_2 = metrics_path.read_bytes()

    assert run_id_1 == run_id_2
    assert bytes_1 == bytes_2


def test_run_detail_endpoint(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    run_id = client.post("/runs", json=_RUN_BODY).json()["data"]["run_id"]
    RUNS.clear()  # force the detail endpoint to read provenance from the registry
    detail = client.get(f"/runs/{run_id}").json()["data"]
    assert detail["run_id"] == run_id
    assert detail["config"]["kind"] == "backtest"
    assert "params" in detail["config"]
    assert "data" in detail["config"]
    assert detail["metrics"]
    # /runs/status must not be shadowed by /runs/{run_id}
    assert client.get("/runs/status").status_code == 200


def test_run_detail_missing_returns_404(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    assert client.get("/runs/does-not-exist").status_code == 404


def test_strategy_run_survives_restart(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    resp = client.post(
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
    run_id = resp.json()["data"]["run_id"]
    assert run_id

    RUNS.clear()
    listed = client.get("/runs").json()["data"]["runs"]
    assert any(row["run_id"] == run_id and row["type"] == "strategy" for row in listed)
    assert client.get(f"/runs/{run_id}/signals").status_code == 200



def test_diff_runs_helper() -> None:
    from bmxbt.artifacts import diff_runs

    base = {
        "config": {
            "kind": "backtest",
            "created_at": "2026-01-01T00:00:00",
            "params": {"fees_bps": 2.0},
            "data": {"symbol": "BTCUSDT"},
        },
        "metrics": {"sharpe": 1.0, "total_return": 5.0},
    }
    other = {
        "config": {
            "kind": "backtest",
            "created_at": "2026-02-01T00:00:00",
            "params": {"fees_bps": 10.0},
            "data": {"symbol": "BTCUSDT"},
        },
        "metrics": {"sharpe": 0.8, "total_return": 3.0},
    }
    result = diff_runs(base, other)
    keys = {row["key"] for row in result["config_diff"]}
    assert "params.fees_bps" in keys
    assert "created_at" not in keys  # volatile identity field, excluded
    assert "data.symbol" not in keys  # identical -> not a diff
    metrics = {row["metric"]: row for row in result["metric_diff"]}
    assert metrics["sharpe"]["delta"] == pytest.approx(-0.2)
    assert metrics["total_return"]["delta"] == pytest.approx(-2.0)


def test_run_diff_endpoint(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    id_a = client.post("/runs", json={**_RUN_BODY, "fees_bps": 2}).json()["data"]["run_id"]
    id_b = client.post("/runs", json={**_RUN_BODY, "fees_bps": 10}).json()["data"]["run_id"]
    assert id_a != id_b  # different fees => different content hash
    RUNS.clear()

    resp = client.get(f"/runs/diff?base={id_a}&other={id_b}")
    assert resp.status_code == 200  # "diff" is not treated as a run id
    data = resp.json()["data"]
    assert data["base"] == id_a and data["other"] == id_b
    keys = {row["key"] for row in data["config_diff"]}
    assert "params.fees_bps" in keys
    assert isinstance(data["metric_diff"], list) and data["metric_diff"]


def test_run_diff_missing_returns_404(monkeypatch, tmp_path: Path) -> None:
    _configure(monkeypatch, tmp_path)
    client = TestClient(app)
    id_a = client.post("/runs", json=_RUN_BODY).json()["data"]["run_id"]
    assert client.get(f"/runs/diff?base={id_a}&other=nope").status_code == 404
