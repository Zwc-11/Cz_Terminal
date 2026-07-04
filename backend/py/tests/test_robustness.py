"""Tests for parameter-space robustness scoring (AUDIT.md Phase 10 / Stage 4)."""

from __future__ import annotations

import math

from bmxbt.optimize.robustness import annotate_neighbor_robustness


def _grid(sharpes: dict) -> list:
    """Build sweep rows over fast in {1,2,3,4,5} x slow in {10,20}. `sharpes` maps
    (fast, slow) -> sharpe; unspecified points default to 1.0."""
    rows = []
    for fast in (1, 2, 3, 4, 5):
        for slow in (10, 20):
            rows.append({"fast": fast, "slow": slow, "sharpe": sharpes.get((fast, slow), 1.0)})
    return rows


def test_plateau_beats_spike() -> None:
    # A spike at (1,10) with poor neighbours vs a plateau around (4,20).
    sharpes = {
        (1, 10): 10.0,  # spike; neighbours (2,10) and (1,20) stay at 1.0
        (4, 20): 5.0,  # plateau centre
        (3, 20): 5.0,
        (5, 20): 5.0,
        (4, 10): 5.0,
    }
    rows = annotate_neighbor_robustness(_grid(sharpes), ["fast", "slow"], ["sharpe"])
    by_point = {(r["fast"], r["slow"]): r for r in rows}
    spike = by_point[(1, 10)]
    plateau = by_point[(4, 20)]
    # Raw sharpe favours the spike, robustness favours the plateau.
    assert spike["sharpe"] > plateau["sharpe"]
    assert plateau["robust_sharpe"] > spike["robust_sharpe"]
    # Spike is smoothed down to its neighbours' median (1.0), plateau stays 5.0.
    assert spike["robust_sharpe"] == 1.0
    assert plateau["robust_sharpe"] == 5.0


def test_nan_excluded_from_robustness() -> None:
    rows = [
        {"fast": 1, "slow": 10, "sharpe": 2.0},
        {"fast": 2, "slow": 10, "sharpe": float("nan")},
        {"fast": 3, "slow": 10, "sharpe": 4.0},
    ]
    annotate_neighbor_robustness(rows, ["fast", "slow"], ["sharpe"])
    # (2,10) neighbours are 2.0 and 4.0 (its own NaN excluded) -> median 3.0.
    assert rows[1]["robust_sharpe"] == 3.0


def test_all_nan_neighbours_gives_nan() -> None:
    rows = [{"fast": 1, "slow": 10, "sharpe": float("nan")}]
    annotate_neighbor_robustness(rows, ["fast", "slow"], ["sharpe"])
    assert math.isnan(rows[0]["robust_sharpe"])


def test_single_point_robust_equals_self() -> None:
    rows = [{"fast": 1, "slow": 10, "sharpe": 3.5}]
    annotate_neighbor_robustness(rows, ["fast", "slow"], ["sharpe"])
    assert rows[0]["robust_sharpe"] == 3.5


def test_empty_or_no_params_noop() -> None:
    assert annotate_neighbor_robustness([], ["fast"], ["sharpe"]) == []
    rows = [{"fast": 1, "sharpe": 2.0}]
    result = annotate_neighbor_robustness(rows, [], ["sharpe"])
    assert "robust_sharpe" not in result[0]
