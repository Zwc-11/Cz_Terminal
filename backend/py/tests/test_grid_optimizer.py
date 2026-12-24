"""Grid optimizer determinism + ProcessPool equivalence (AUDIT.md Phase 3 #6, Phase 6)."""

from __future__ import annotations

import math

import bmxbt.engine.optimization as opt
from bmxbt.engine.optimization import iter_grid_rows, prepare_ma_cache


def _data(n: int = 120):
    closes = [100.0 + 5.0 * math.sin(i / 5.0) + i * 0.05 for i in range(n)]
    timestamps = [i * 60_000 for i in range(n)]
    return timestamps, closes


def _run(max_workers: int):
    timestamps, closes = _data()
    cache = prepare_ma_cache(closes, [5, 10, 15, 20, 30, 40])
    return list(
        iter_grid_rows(
            ["fast_period", "slow_period"],
            [[5, 10, 15, 20], [30, 40]],
            timestamps,
            [closes[0], *closes[:-1]],
            closes,
            cache,
            "fast",
            2.0,
            max_workers=max_workers,
        )
    )


def test_grid_rows_deterministic_and_ordered() -> None:
    first = _run(1)
    second = _run(1)
    # Deterministic order follows itertools.product over the value lists.
    assert [(r["fast_period"], r["slow_period"]) for r in first] == [
        (5, 30), (5, 40), (10, 30), (10, 40), (15, 30), (15, 40), (20, 30), (20, 40)
    ]
    assert [r["combo_id"] for r in first] == [r["combo_id"] for r in second]
    assert [r["sharpe"] for r in first] == [r["sharpe"] for r in second]


def test_processpool_matches_serial(monkeypatch) -> None:
    # Force the parallel branch for this small grid, then confirm the ProcessPool
    # results are identical (order + values) to the serial path.
    monkeypatch.setattr(opt, "_PARALLEL_MIN_COMBOS", 4)
    serial = _run(1)
    parallel = _run(2)
    assert [r["combo_id"] for r in parallel] == [r["combo_id"] for r in serial]
    assert [r["sharpe"] for r in parallel] == [r["sharpe"] for r in serial]
    assert [r["total_return"] for r in parallel] == [r["total_return"] for r in serial]
    assert [r["max_drawdown"] for r in parallel] == [r["max_drawdown"] for r in serial]
