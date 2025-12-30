import polars as pl

from bmxbt.io.ingest import _normalize_book_depth, _normalize_trades


def test_normalize_trades() -> None:
    df = pl.DataFrame(
        {
            "timestamp": [1_700_000_000_000, 1_700_000_000_500],
            "price": [100.0, 101.0],
            "qty": [0.5, 0.25],
            "isBuyerMaker": [True, False],
        }
    )
    out = _normalize_trades(df, "auto")
    assert out.columns == ["ts", "price", "qty", "side"]
    assert out.get_column("side").to_list() == [-1, 1]


def test_normalize_book_depth() -> None:
    df = pl.DataFrame(
        {
            "timestamp": [1_700_000_000_000],
            "bids[0].price": [100.0],
            "bids[0].qty": [1.0],
            "bids[1].price": [99.5],
            "bids[1].qty": [2.0],
            "asks[0].price": [100.5],
            "asks[0].qty": [1.5],
            "asks[1].price": [101.0],
            "asks[1].qty": [1.2],
        }
    )
    out = _normalize_book_depth(df, depth_levels=2, timestamp_unit="auto")
    assert out.columns[0] == "ts"
    assert out.get_column("bid_px_1")[0] == 100.0
    assert out.get_column("ask_qty_2")[0] == 1.2
