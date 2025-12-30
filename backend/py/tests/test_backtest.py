import polars as pl

from bmxbt.backtest.engine import run_bar_backtest


def test_backtest_pnl_positive() -> None:
    bars = pl.DataFrame(
        {
            "bar_ts": [0, 1000, 2000],
            "open": [100.0, 101.0, 102.0],
            "high": [101.0, 102.0, 103.0],
            "low": [99.0, 100.0, 101.0],
            "close": [101.0, 102.0, 103.0],
            "volume": [1.0, 1.0, 1.0],
            "trade_count": [1, 1, 1],
        }
    )
    book = pl.DataFrame(
        {
            "ts": [0, 1000, 2000],
            "bid_px_1": [99.5, 100.5, 101.5],
            "bid_qty_1": [5.0, 5.0, 5.0],
            "ask_px_1": [100.5, 101.5, 102.5],
            "ask_qty_1": [5.0, 5.0, 5.0],
        }
    )
    result = run_bar_backtest(
        bars,
        book,
        depth_levels=1,
        fees_bps=0.0,
        qty=1.0,
        use_rust=False,
    )
    assert result.equity.get_column("equity")[-1] > 0.0
