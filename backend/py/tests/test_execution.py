from bmxbt.execution.model import fill_market_order


def test_fill_market_order_vwap() -> None:
    bid_px = [99.0, 98.5]
    bid_qty = [1.0, 2.0]
    ask_px = [101.0, 101.5]
    ask_qty = [1.0, 2.0]
    fill_px, filled_qty, levels_used = fill_market_order(
        bid_px, bid_qty, ask_px, ask_qty, side=1, qty=2.0, use_rust=False
    )
    assert filled_qty == 2.0
    assert round(fill_px, 4) == 101.25
    assert levels_used == 2
