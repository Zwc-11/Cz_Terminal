"""The paper runners: nothing chosen, sized or filled with what came later."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("bmxbt")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def frame(prices: np.ndarray, step: str) -> pd.DataFrame:
    dt = pd.date_range("2024-01-01", periods=len(prices), freq=step, tz="UTC")
    return pd.DataFrame({"dt": dt, "open": prices, "high": prices, "low": prices, "close": prices})


@pytest.fixture
def papers():
    pytest.importorskip("statsmodels")
    pytest.importorskip("scipy")
    from runners import run_exact_paper_native_backtests

    return run_exact_paper_native_backtests


def test_a_weeks_size_does_not_know_its_own_result(papers) -> None:
    rng = np.random.default_rng(3)
    days = 200
    walk = [100 * np.exp(np.cumsum(rng.normal(0, 0.03, days))) for _ in range(3)]
    given = papers.run_vol_managed_momentum_reduced(*(frame(p, "1D") for p in walk))
    week = len(given["selections"]) - 1
    start = pd.Timestamp(given["selections"][week]["rebalance_day"])
    later = [np.where(frame(p, "1D")["dt"] > start, p * 3 - 2 * p[0], p) for p in walk]
    later = [np.maximum(p, 1.0) for p in later]
    changed = papers.run_vol_managed_momentum_reduced(*(frame(p, "1D") for p in later))

    def size(result) -> float:
        earned = result["equity"].pct_change().iloc[week]
        return earned / result["selections"][week]["raw_weekly_return"]

    assert given["selections"][week]["raw_weekly_return"] != pytest.approx(
        changed["selections"][week]["raw_weekly_return"]
    )
    assert size(given) == pytest.approx(size(changed))
    assert given["reported_variant"] == changed["reported_variant"] == "j8"


def test_grid_reports_all_grids_and_no_money_that_was_only_paid_in(papers) -> None:
    rng = np.random.default_rng(5)
    bars = frame(100 * np.exp(np.cumsum(rng.normal(-0.0002, 0.004, 4000))), "1min")
    result = papers.run_dynamic_grid(bars, [0.01, 0.03], [2, 5])
    assert len(result["sweep"]) == 4 and "best" not in result
    paid = sum(row["money_input"] for row in result["sweep"])
    assert result["total_return"] == pytest.approx(
        sum(row["final_value"] for row in result["sweep"]) / paid - 1
    )
    curve = result["equity"]
    assert curve.iloc[-1] / (paid / 4) - 1 == pytest.approx(result["total_return"])
    assert -1 < result["max_drawdown"] <= 0
