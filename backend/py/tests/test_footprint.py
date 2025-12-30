import polars as pl

from bmxbt.features.footprint import build_footprint


def test_footprint_aggregation() -> None:
    df = pl.DataFrame(
        {
            "ts": [0, 1000, 2000, 3000],
            "price": [100.0, 100.1, 100.0, 100.2],
            "qty": [1.0, 2.0, 1.5, 1.0],
            "side": [1, -1, 1, -1],
        }
    )
    footprint = build_footprint(df, tf="5s", tick_size=0.1, use_rust=False)
    row = footprint.filter(
        (pl.col("bar_ts") == 0) & (pl.col("price_level") == 100.0)
    ).to_dicts()[0]
    assert row["ask_vol"] == 2.5
    assert row["bid_vol"] == 0.0
    assert row["ask_count"] == 2
    assert row["bid_count"] == 0
