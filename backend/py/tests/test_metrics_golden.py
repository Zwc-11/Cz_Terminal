"""Golden metrics tests: unified Sharpe convention + crash/edge guards.

AUDIT.md Phase 3 (metrics), Phase 4 items 23-24, Phase 19 action 5:
- daily-resampled sqrt(365) Sharpe,
- negative terminal equity must not crash (old code produced a complex CAGR),
- profit_factor ranks a no-loss run above ordinary runs.
"""

from __future__ import annotations

import polars as pl

from bmxbt.backtest.metrics import PROFIT_FACTOR_NO_LOSS, compute_metrics

DAY = 24 * 3600 * 1000


def _equity_df(ts, eq):
    df = pl.DataFrame({"ts": list(ts), "equity": [float(x) for x in eq]})
    running = df.get_column("equity").cum_max()
    dd = (df.get_column("equity") - running) / running
    return df.with_columns(dd.alias("drawdown"))


def test_flat_equity_is_zero_everything():
    eq = _equity_df([0, DAY, 2 * DAY], [100_000, 100_000, 100_000])
    m = compute_metrics(eq, [], pl.DataFrame(), tf_ms=60_000)
    assert m["total_return"] == 0.0
    assert abs(m["cagr"]) < 1e-9
    assert m["sharpe"] == 0.0
    assert m["max_drawdown"] == 0.0
    assert m["equity_nonpositive"] == 0.0


def test_negative_terminal_equity_does_not_crash():
    # Old code did (end/start)**(1/years) with end<0 -> complex number -> JSON crash.
    eq = _equity_df([0, DAY], [100_000, -5_000])
    m = compute_metrics(eq, [], pl.DataFrame(), tf_ms=60_000)
    assert isinstance(m["cagr"], float)  # not complex
    assert m["cagr"] == -1.0
    assert m["equity_nonpositive"] == 1.0
    assert m["total_return"] < -1.0


def test_profit_factor_no_loss_ranks_high():
    trades = [{"pnl": 5.0}, {"pnl": 3.0}, {"pnl": 1.0}]  # all winners
    eq = _equity_df([0, DAY], [100_000, 100_009])
    m = compute_metrics(eq, trades, pl.DataFrame(), tf_ms=60_000)
    assert m["profit_factor"] == PROFIT_FACTOR_NO_LOSS
    assert m["win_rate"] == 1.0


def test_profit_factor_with_losses_is_ratio():
    trades = [{"pnl": 6.0}, {"pnl": -2.0}, {"pnl": -1.0}]
    eq = _equity_df([0, DAY], [100_000, 100_003])
    m = compute_metrics(eq, trades, pl.DataFrame(), tf_ms=60_000)
    assert abs(m["profit_factor"] - (6.0 / 3.0)) < 1e-9


def test_uptrend_has_positive_sharpe():
    eq = _equity_df(
        [0, DAY, 2 * DAY, 3 * DAY, 4 * DAY],
        [100_000, 101_000, 102_000, 103_000, 104_000],
    )
    m = compute_metrics(eq, [], pl.DataFrame(), tf_ms=60_000)
    assert m["sharpe"] > 0.0
    assert m["cagr"] > 0.0
