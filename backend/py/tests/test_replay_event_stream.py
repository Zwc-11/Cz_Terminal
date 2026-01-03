from bmxbt.engine.replay.event_stream import merge_event_stream
from bmxbt.engine.replay.models import SnapshotEvent, TradeEvent


def test_merge_event_stream_snapshot_first() -> None:
    trades = iter(
        [
            TradeEvent(ts=1000, price=10.0, qty=1.0, side=1),
            TradeEvent(ts=3000, price=12.0, qty=1.0, side=-1),
        ]
    )
    snapshots = iter(
        [
            SnapshotEvent(ts=1000, bids=[(9.9, 1.0)], asks=[(10.1, 1.0)]),
            SnapshotEvent(ts=2000, bids=[(10.0, 1.0)], asks=[(10.2, 1.0)]),
        ]
    )

    events = list(merge_event_stream(trades, snapshots, snapshot_first=True))
    assert isinstance(events[0], SnapshotEvent)
    assert isinstance(events[1], TradeEvent)
    assert isinstance(events[2], SnapshotEvent)
    assert isinstance(events[3], TradeEvent)
    assert events[0].ts == 1000
    assert events[1].ts == 1000


def test_merge_event_stream_trade_first() -> None:
    trades = iter([TradeEvent(ts=1000, price=10.0, qty=1.0, side=1)])
    snapshots = iter([SnapshotEvent(ts=1000, bids=[(9.9, 1.0)], asks=[(10.1, 1.0)])])

    events = list(merge_event_stream(trades, snapshots, snapshot_first=False))
    assert isinstance(events[0], TradeEvent)
    assert isinstance(events[1], SnapshotEvent)
