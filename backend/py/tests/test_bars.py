import polars as pl

from bmxbt.features.bars import _bars_from_trades, _resample_bars


def test_bar_building() -> None:
    df = pl.DataFrame(
        {
            "ts": [0, 500, 1500, 1900],
            "price": [100.0, 101.0, 102.0, 101.5],
            "qty": [1.0, 1.0, 1.0, 2.0],
            "side": [1, -1, 1, -1],
        }
    )
    bars = _bars_from_trades(df, tf_ms=1000, start_ms=0, end_ms=2000)
    first = bars.row(0)
    assert first[bars.columns.index("open")] == 100.0
    assert first[bars.columns.index("close")] == 101.0
    resampled = _resample_bars(bars, tf_ms=2000)
    assert resampled.height == 2
