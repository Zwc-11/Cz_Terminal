"""No strategy in this folder may see the future.

Each builder runs on synthetic prices, then again with everything after a moment removed, then
replaced by nonsense (bmxbt.research.future_blind). A decision before that moment that changes has
used the future. What the code before 24 December 2026 knew is listed in docs/backtesting-model.md.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import polars as pl
import pytest

ROOT = Path(__file__).resolve().parents[1]
for folder in (ROOT, ROOT.parent / "backend" / "py" / "src"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

for needed in ("sklearn", "scipy", "statsmodels", "catboost", "optuna", "matplotlib"):
    pytest.importorskip(needed)

from bmxbt.research.future_blind import Frame, FutureUsed, assert_blind  # noqa: E402
from common.schedule import decided_changes, fast_bar_replay  # noqa: E402

DAY = 86_400_000
START = 1_764_547_200_000  # 2025-12-01, midnight UTC


def price_bars(n: int, bar_ms: int, seed: int = 0, drift: float = 0.0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    calm = np.exp(0.5 * np.sin(np.arange(n) / 150))
    close = 100 * np.exp(np.cumsum(rng.normal(drift, 0.002, n) * calm))
    opened = np.append(100.0, close[:-1])
    return pd.DataFrame(
        {
            "ts": START + np.arange(n, dtype=np.int64) * bar_ms,
            "open": opened,
            "high": np.maximum(opened, close) * (1 + rng.exponential(0.0008, n)),
            "low": np.minimum(opened, close) * (1 - rng.exponential(0.0008, n)),
            "close": close,
            "volume": rng.exponential(10.0, n),
        }
    )


def known(bars: pd.DataFrame, bar_ms: int) -> dict[str, Frame]:
    return {"bars": Frame(bars, bars["ts"].to_numpy() + bar_ms)}


def as_table(changes: list[list[float]], before: int | None = None) -> pd.DataFrame:
    """Planned exits at the end of the period are fixed beforehand and not a decision."""
    rows = [c for c in changes if before is None or c[0] < before]
    return pd.DataFrame(rows, columns=["ts", "target"]).astype({"ts": "int64", "target": float})


# --- schedules -----------------------------------------------------------------


def test_a_decision_is_stamped_with_the_close_of_its_bar_and_sized_by_it() -> None:
    changes = decided_changes([0, 10, 20, 30, 40], [0, 1, 1, -1, -1], bar_ms=10, notional_usd=100, close=[5, 10, 20, 25, 1])
    assert changes == [[20, 10.0], [40, -4.0]]
    planned = decided_changes([0, 10, 20, 30, 40], [0, 1, 1, -1, -1], bar_ms=10, qty=2, flat_at=40)
    assert planned == [[20, 2.0], [40, 0.0]]
    with pytest.raises(ValueError, match="either"):
        decided_changes([0], [1], bar_ms=1)
    with pytest.raises(ValueError, match="closing"):
        decided_changes([0], [1], bar_ms=1, notional_usd=1)
    with pytest.raises(ValueError, match="every bar"):
        decided_changes([0, 1], [1], bar_ms=1, qty=1)


def test_the_fast_account_trades_at_the_next_open() -> None:
    ts, o, c = np.array([0, 10, 20]), np.array([100.0, 110.0, 120.0]), np.array([105.0, 115.0, 130.0])
    account = fast_bar_replay(ts, o, c, [[10, 1.0], [20, 0.0]], cost_rate=0.001, initial_cash=0)
    assert account["position"].tolist() == [0, 1, 0]
    # Decided at the close of bar 0 (105), bought at the open of bar 1 (110), sold at 120.
    assert account["equity"].tolist() == pytest.approx([0, 5 - 0.11, 10 - 0.11 - 0.12])


# --- the quality pipeline --------------------------------------------------------


def quality_positions(kind: str, bar: str, bar_ms: int):  # type: ignore[no-untyped-def]
    from quality_full_dataset import features, quality_search, scoring, walkforward

    def decide(frames):  # type: ignore[no-untyped-def]
        bars = frames["bars"].reset_index(drop=True)
        feat = features._build_feature_frame(bars)
        ret = features._build_labels(bars)["ret_fwd_1"].to_numpy(dtype=float)
        context = features._build_entry_context(feat)
        keys = pd.to_datetime(bars["ts"], unit="ms", utc=True).dt.strftime("%Y-%m-%d").to_numpy()
        days = sorted(set(keys))
        if kind == "lasso":
            score, _ = scoring._score_lasso_factor_walkforward(
                feat, ret, day_keys=keys, days=days, lookback_days=3, min_train_days=2
            )
        else:
            build = {"micro": scoring._score_microstructure, "nn": scoring._score_nn_style}[kind]
            score, _ = build(feat)
        result = walkforward._build_walkforward_positions(
            score=score, fwd_ret=ret, day_keys=keys, days=days, ann_factor=100.0, lookback_days=3,
            min_train_days=2, min_trades=4, max_trades=400, size_with_confidence=True,
            quantiles=[0.6, 0.8], holds=[3], entry_context=context,
            entry_methods=["baseline_score", "paper_macro_trend_follow"],
            risk_overlays=[{"name": "shock_guard"}], warmup_bootstrap_bars=80, min_day_trades=6,
            min_day_trade_coverage=0.0, bars_per_day=DAY // bar_ms,
        )  # fmt: skip
        position = quality_search._apply_macro_bias_postfilter(
            position=result["position"], day_keys=keys, entry_context=context, bar_interval=bar, score_kind=kind
        )
        return pd.DataFrame({"ts": bars["ts"] + bar_ms, "position": position})

    return decide


@pytest.mark.parametrize("kind", ["micro", "nn", "lasso"])
def test_the_walk_forward_does_not_know_the_day_it_trades(kind: str) -> None:
    minute = 5 * 60_000
    bars = price_bars(288 * 6, minute, seed=4, drift=0.00002)
    decide = quality_positions(kind, "15m", minute)
    assert np.abs(decide({"bars": bars})["position"]).sum() > 50
    assert_blind(decide, known(bars, minute), cuts=8)


def test_the_check_would_have_caught_the_old_walk_forward(monkeypatch: pytest.MonkeyPatch) -> None:
    """The old rule judged the trend of a day by the whole day."""
    from quality_full_dataset import quality_search

    def whole_day(*, position, day_keys, entry_context, bar_interval, score_kind):  # type: ignore[no-untyped-def]
        out = position.copy()
        for day in np.unique(day_keys):
            mask = day_keys == day
            bias = quality_search._macro_day_bias({k: v[mask] for k, v in entry_context.items()})
            out[mask] = bias if bias else out[mask]
        return out

    monkeypatch.setattr(quality_search, "_apply_macro_bias_postfilter", whole_day)
    minute = 5 * 60_000
    bars = price_bars(288 * 6, minute, seed=4, drift=0.00002)
    with pytest.raises(FutureUsed):
        assert_blind(quality_positions("micro", "15m", minute), known(bars, minute), cuts=8)


def test_a_day_of_the_quality_pipeline_ends_flat_and_is_sized_by_known_prices() -> None:
    from quality_full_dataset.reporting import _build_day_signal_changes

    minute = 60_000
    ts = START + np.arange(1440, dtype=np.int64) * minute
    pos = np.where(np.arange(1440) >= 700, 1.0, 0.0)
    close = np.linspace(100, 200, 1440)
    changes = _build_day_signal_changes(ts, pos, 1.0, bar_ms=minute, notional_usd=1000.0, day_close=close)
    assert changes == [[START + 701 * minute, 1000.0 / close[700]], [START + 1439 * minute, 0.0]]


# --- timing indicators -----------------------------------------------------------


def test_the_timing_indicators_trade_one_bar_after_the_signal() -> None:
    from strategies.crypto_only_papers.build_signals import build_crypto_only_paper_signals

    hour = 3_600_000
    bars = price_bars(900, hour, seed=2)

    def decide(frames):  # type: ignore[no-untyped-def]
        b = frames["bars"].reset_index(drop=True)
        # The position held in a bar is taken as it opens.
        held = {build.name: build.position for build in build_crypto_only_paper_signals(b, tf="1h")}
        return pd.DataFrame({"ts": b["ts"] + 1, **held})

    full = decide({"bars": bars})
    assert len(full.columns) == 6
    assert (full.drop(columns="ts").diff().abs().sum() > 5).all()
    assert_blind(decide, known(bars, hour), cuts=8)


def test_a_lagged_position_is_sized_by_the_last_close_before_it() -> None:
    from quality_full_dataset.reporting import _to_signal_changes

    changes = _to_signal_changes(
        np.array([0, 10, 20, 30]), np.array([0.0, 1.0, 1.0, 1.0]), notional_usd=100.0,
        known_price=np.array([1.0, 5.0, 7.0, 9.0]),
    )  # fmt: skip
    assert changes == [[10, 20.0], [30, 0.0]]


# --- models that are fitted on one period and trade the next ------------------------


class _Bars:
    """Stands in for the data lake."""

    def __init__(self, bars: pd.DataFrame) -> None:
        self.bars = bars

    def __call__(self, cache, lake, symbol, tf, start, end):  # type: ignore[no-untyped-def]
        return pl.from_pandas(self.bars), "synthetic"


@pytest.mark.parametrize("name", ["lasso_factor", "nn_trading"])
def test_fitted_models_do_not_know_the_period_they_trade(
    name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import importlib

    module = importlib.import_module(f"strategies.{name}.build_signals")
    bar_ms, test_start = 5 * 60_000, START + 4 * DAY
    bars = price_bars(288 * 6, bar_ms, seed=3)
    # A reversal that can be learned, so that the models trade at all.
    move = np.zeros(len(bars))
    noise = np.random.default_rng(5).normal(0, 0.002, len(bars))
    for i in range(1, len(bars)):
        move[i] = -0.6 * move[i - 1] + noise[i]
    bars["close"] = 100 * np.exp(np.cumsum(move))
    bars["open"] = bars["close"].shift(1).fillna(100.0)
    bars["high"], bars["low"] = bars[["open", "close"]].max(axis=1), bars[["open", "close"]].min(axis=1)
    lake = _Bars(bars)
    monkeypatch.setattr(module, "load_market_bars", lake)
    monkeypatch.setattr(module, "load_settings", lambda: type("S", (), {"cache_root": "", "lake_root": ""}))
    extra = {"fwin_choices": (2, 3), "alpha": 0.001} if name == "nn_trading" else {}

    def decide(frames):  # type: ignore[no-untyped-def]
        lake.bars = frames["bars"].reset_index(drop=True)
        result = module.build_signals(
            symbol="X", train_start="2025-12-01", train_end="2025-12-04", test_start="2025-12-05",
            test_end="2025-12-06", artifacts_dir=tmp_path, notional_usd=1000.0, **extra,
        )  # fmt: skip
        return as_table(result.strategy_params["signal_changes"], before=START + 6 * DAY - bar_ms)

    full = decide({"bars": bars})
    assert len(full) > 10
    assert full["ts"].min() >= test_start + bar_ms
    frames = known(bars, bar_ms)
    # A check that cuts inside the training period has nothing to trade: start after 2 hours of test.
    first = int(np.searchsorted(frames["bars"].known_at, test_start + 24 * bar_ms))
    late = {"bars": Frame(bars.iloc[first:], frames["bars"].known_at[first:])}
    past = bars.iloc[:first]

    def with_history(changed):  # type: ignore[no-untyped-def]
        return decide({"bars": pd.concat([past, changed["bars"]])})

    assert_blind(with_history, late, cuts=2 if name == "nn_trading" else 5)


def test_training_labels_end_before_the_test_begins() -> None:
    from strategies.explainable_microstructure.build_signals import _training_rows
    from strategies.nn_trading.build_signals import _resolved_before

    seconds = pl.DataFrame({"sec_ts": np.arange(0, 20_000, 1000), "target_3s": np.arange(20.0)})
    rows = _training_rows(seconds, 0, 9_999, 10_000)
    # The label of second s is the price of second s+3, known at s+4.
    assert rows["sec_ts"].max() + 4_000 == 10_000
    bars = pd.DataFrame({"ts": np.arange(10) * 100})
    assert _resolved_before(bars, 3, 100, 600).to_numpy().nonzero()[0].tolist() == [0, 1, 2]


def test_seconds_vote_only_when_their_bar_is_over() -> None:
    from strategies.explainable_microstructure.build_signals import bar_changes

    n = 1200
    rng = np.random.default_rng(1)
    data = pd.DataFrame(
        {"ts": np.arange(n, dtype=np.int64) * 1000, "mid": 100 + rng.normal(0, 1, n), "sig": rng.normal(0, 1, n)}
    )

    def decide(frames):  # type: ignore[no-untyped-def]
        f = frames["seconds"]
        table = pl.DataFrame({"sec_ts": f["ts"].to_numpy(), "mid": f["mid"].to_numpy()})
        changes, _ = bar_changes(
            table, np.sign(f["sig"].to_numpy()), tf_ms=10_000, bar_signal_threshold=0.1, min_hold_bars=2,
            direction=1.0, qty=None, notional_usd=100.0, flat_at=None,
        )  # fmt: skip
        # A bar that the data cuts in half is not over: whoever trades it live waits for its end.
        return as_table([c for c in changes if c[0] <= f["ts"].max() + 1000])

    assert len(decide({"seconds": data})) > 20
    assert_blind(decide, {"seconds": Frame(data, data["ts"].to_numpy() + 1000)}, cuts=10)


def test_a_snapshot_gets_only_trades_that_came_before_it() -> None:
    from strategies.jump_style_alpha.build_signals import _attach_finished_buckets

    buckets = pl.DataFrame({"bucket_ts": [0, 5000, 10_000], "flow": [1.0, 2.0, 3.0]})
    snapshots = pl.DataFrame({"ts": [4_999, 5_000, 9_999, 10_000, 12_000]})
    joined = _attach_finished_buckets(snapshots, buckets, 5_000)
    assert joined["flow"].to_list() == [None, 1.0, 1.0, 2.0, 2.0]


# --- event fills -------------------------------------------------------------------


def test_the_pairs_strategy_trades_after_the_close_it_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    from runners import run_paper_event_fill_reduced as runner

    bar_ms = 5 * 60_000
    n = 4 * 7 * 288 + 700
    rng = np.random.default_rng(8)
    common = np.cumsum(rng.normal(0, 0.001, n))

    def around(size: float) -> np.ndarray:
        gap = np.zeros(n)
        for i in range(1, n):
            gap[i] = 0.95 * gap[i - 1] + rng.normal(0, size)
        return gap

    prices = {
        "BTCUSDT": 100 * np.exp(common),
        "ETHUSDT": 100 * np.exp(common + around(0.002)),
        "SOLUSDT": 100 * np.exp(common + around(0.002)),
    }
    table = pd.DataFrame({"ts": START + np.arange(n, dtype=np.int64) * bar_ms, **prices})
    current = {"table": table}

    def load(symbol, tf, start, end):  # type: ignore[no-untyped-def]
        t = current["table"]
        return pd.DataFrame({"dt": pd.to_datetime(t["ts"], unit="ms"), "close": t[symbol]})

    monkeypatch.setattr(runner, "_load_cached_bars", load)

    def decide(frames):  # type: ignore[no-untyped-def]
        current["table"] = frames["bars"].reset_index(drop=True)
        schedules, _ = runner._build_copula_schedules("", "", 1000.0)
        rows = [(int(ts), s, q) for s, changes in schedules.items() for ts, q in changes]
        out = pd.DataFrame(rows, columns=["ts", "symbol", "qty"]).astype({"ts": "int64", "qty": float})
        return out.sort_values(["ts", "symbol"])

    full = decide({"bars": table})
    assert len(full) > 10
    # The price of every entry is the close that was known at its stamp.
    closes = table.set_index(table["ts"] + bar_ms)
    entries = full[full["qty"] != 0]
    value = entries["qty"].abs().to_numpy() * [closes.loc[t, s] for t, s in zip(entries["ts"], entries["symbol"])]
    total = pd.Series(value).groupby(entries["ts"].to_numpy()).sum()
    assert total.to_numpy() == pytest.approx(np.full(len(total), 1000.0))


def test_next_trade_fill_never_uses_an_old_price() -> None:
    from runners.run_paper_event_fill_reduced import _next_trade_fill

    trades = {"ts": np.array([10, 20]), "price": np.array([1.0, 2.0])}
    assert _next_trade_fill(trades, 11) == (20, 2.0)
    assert _next_trade_fill(trades, 21) is None


def test_the_momentum_strategy_does_not_size_a_week_by_its_own_return() -> None:
    from runners.run_exact_paper_native_backtests import momentum_weeks

    n = 260
    rng = np.random.default_rng(4)
    day = pd.date_range("2025-01-01", periods=n, freq="1D", tz="UTC")
    prices = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.03, (n, 3)), axis=0)), columns=["A", "B", "C"])
    prices["ts"] = np.arange(n, dtype=np.int64) * DAY

    def decide(frames):  # type: ignore[no-untyped-def]
        p = frames["days"][["A", "B", "C"]].copy()
        p.index = day[: len(p)]
        weeks = momentum_weeks(p, lookback_weeks=4)
        rows = [((w.rebalance_day - day[0]).days * DAY + DAY, w.winner, w.loser, w.scale) for w in weeks]
        return pd.DataFrame(rows, columns=["ts", "winner", "loser", "scale"]).astype({"ts": "int64"})

    assert decide({"days": prices})["scale"].nunique() > 10
    assert_blind(decide, {"days": Frame(prices, prices["ts"].to_numpy() + DAY)}, cuts=12)
