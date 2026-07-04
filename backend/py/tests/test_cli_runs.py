"""Tests for the registry-backed CLI run-inspection commands (Stage 3)."""

from __future__ import annotations

from pathlib import Path

import polars as pl
from typer.testing import CliRunner

from bmxbt.artifacts import RunRegistry
from bmxbt.cli import app

runner = CliRunner()


def _seed_run(tmp_path: Path) -> str:
    run_id = "abc123def4567890"
    RunRegistry(tmp_path / "runs").save(
        run_id,
        kind="backtest",
        params={"fees_bps": 2.0},
        data_manifest={"symbol": "BTCUSDT", "tf": "5m"},
        metrics={"sharpe": 1.5, "total_return": 3.2},
        equity=pl.DataFrame({"ts": [1], "equity": [100.0]}),
        trades=[],
    )
    return run_id


def test_runs_list_shows_persisted_run(monkeypatch, tmp_path: Path) -> None:
    run_id = _seed_run(tmp_path)
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    result = runner.invoke(app, ["runs-list"])
    assert result.exit_code == 0
    assert run_id in result.stdout
    assert "BTCUSDT" in result.stdout


def test_runs_show_prints_config_and_metrics(monkeypatch, tmp_path: Path) -> None:
    run_id = _seed_run(tmp_path)
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    result = runner.invoke(app, ["runs-show", run_id])
    assert result.exit_code == 0
    assert "sharpe" in result.stdout
    assert "BTCUSDT" in result.stdout


def test_runs_show_missing_run_errors(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    result = runner.invoke(app, ["runs-show", "does-not-exist"])
    assert result.exit_code != 0


def test_runs_list_empty(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DATA_ROOT", str(tmp_path))
    result = runner.invoke(app, ["runs-list"])
    assert result.exit_code == 0
    assert "no runs found" in result.stdout
