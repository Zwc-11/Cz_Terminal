from __future__ import annotations

from ms_sop21.market.orderbook import LocalOrderBook


def _snapshot() -> dict:
    return {
        "lastUpdateId": 100,
        "bids": [["100.0", "1.0"], ["99.5", "2.0"]],
        "asks": [["101.0", "1.5"], ["101.5", "3.0"]],
    }


def test_orderbook_snapshot_bridge_and_updates() -> None:
    ob = LocalOrderBook(symbol="BTCUSDT", rest_depth_url="http://unused")
    ob.apply_snapshot(_snapshot())

    ev1 = {
        "U": 99,
        "u": 101,
        "pu": 100,
        "b": [["100.0", "2.0"]],
        "a": [["101.0", "1.2"]],
    }
    m1 = ob.ingest_depth_event(ev1, recv_ts_ms=1_000)
    assert m1 is not None
    assert ob.book_stable is True
    assert ob.last_update_id == 101
    assert ob.bids[100.0] == 2.0
    assert ob.asks[101.0] == 1.2

    ev2 = {
        "U": 102,
        "u": 103,
        "pu": 101,
        "b": [["100.5", "1.7"]],
        "a": [["101.2", "2.4"]],
    }
    m2 = ob.ingest_depth_event(ev2, recv_ts_ms=1_100)
    assert m2 is not None
    assert ob.book_stable is True
    assert ob.last_update_id == 103
    assert ob.best_bid == 100.5
    assert ob.best_ask == 101.0


def test_orderbook_gap_forces_resync() -> None:
    ob = LocalOrderBook(symbol="BTCUSDT", rest_depth_url="http://unused")
    ob.apply_snapshot(_snapshot())

    ok = {
        "U": 99,
        "u": 101,
        "pu": 100,
        "b": [["100.0", "2.0"]],
        "a": [["101.0", "1.2"]],
    }
    assert ob.ingest_depth_event(ok, recv_ts_ms=1_000) is not None

    gap = {
        "U": 106,
        "u": 107,
        "pu": 105,
        "b": [["100.0", "1.0"]],
        "a": [["101.0", "1.0"]],
    }
    out = ob.ingest_depth_event(gap, recv_ts_ms=1_200)
    assert out is None
    assert ob.book_stable is False
    assert ob.needs_resync is True
