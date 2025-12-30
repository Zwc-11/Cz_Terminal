from __future__ import annotations

from datetime import datetime, timezone

import polars as pl

from bmxbt.config import Settings
from bmxbt.engine.replay.engine import MarketReplayEngine, ReplayConfig, load_python_strategy
from bmxbt.engine.replay.event_stream import merge_event_stream, iter_snapshot_events, iter_trade_events, estimate_event_counts
from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.models import Fill, FillModel, OrderType, SnapshotEvent, TradeEvent
from bmxbt.engine.replay.portfolio import PortfolioState


def test_merge_event_stream_ordering():
    trades = iter([
        TradeEvent(ts=2, price=100.0, qty=1.0, side=1, raw={}),
        TradeEvent(ts=4, price=101.0, qty=1.0, side=-1, raw={}),
    ])
    snapshots = iter([
        SnapshotEvent(ts=2, bids=[(99.0, 1.0)], asks=[(101.0, 1.0)]),
        SnapshotEvent(ts=3, bids=[(99.0, 1.0)], asks=[(101.0, 1.0)]),
    ])
    events = list(merge_event_stream(trades, snapshots))
    assert isinstance(events[0], SnapshotEvent)
    assert isinstance(events[1], TradeEvent)
    assert isinstance(events[2], SnapshotEvent)
    assert events[0].ts == 2
    assert events[1].ts == 2


def test_market_order_vwap_fill():
    market = MarketState(ts=0)
    market.update_snapshot(
        0,
        bids=[BookLevel(price=99.0, qty=1.0)],
        asks=[BookLevel(price=101.0, qty=1.0), BookLevel(price=102.0, qty=2.0)],
    )
    config = ReplayConfig(symbol="BTCUSDT", start_ts=0, end_ts=1)
    execution = ExecutionEngine(config, market)
    order = execution.place_order(side=1, qty=3.0, order_type=OrderType.MARKET, price=None, ts=0)
    report = execution.on_snapshot(ts=0)
    assert report.fills
    fill = report.fills[0]
    assert order.remaining == 0
    assert round(fill.price, 2) == round((1 * 101.0 + 2 * 102.0) / 3.0, 2)


def test_limit_fill_models_deterministic():
    market = MarketState(ts=0)
    market.update_snapshot(
        0,
        bids=[BookLevel(price=100.0, qty=2.0)],
        asks=[BookLevel(price=101.0, qty=2.0)],
    )
    config = ReplayConfig(
        symbol="BTCUSDT",
        start_ts=0,
        end_ts=2,
        fill_model=FillModel.PROBABILISTIC,
        queue_alpha=0.5,
        seed=7,
        deterministic=True,
    )
    execution_a = ExecutionEngine(config, market)
    execution_b = ExecutionEngine(config, market)

    execution_a.place_order(side=1, qty=1.0, order_type=OrderType.LIMIT, price=100.0, ts=0)
    execution_b.place_order(side=1, qty=1.0, order_type=OrderType.LIMIT, price=100.0, ts=0)

    report_a = execution_a.on_trade(trade_price=100.0, trade_qty=1.0, trade_side=-1, ts=1)
    report_b = execution_b.on_trade(trade_price=100.0, trade_qty=1.0, trade_side=-1, ts=1)

    assert len(report_a.fills) == len(report_b.fills)


def test_fee_and_pnl_accounting():
    portfolio = PortfolioState(cash=1000.0)
    buy = Fill(order_id="1", ts=0, side=1, qty=1.0, price=100.0, fee=1.0, liquidity="taker")
    sell = Fill(order_id="2", ts=1, side=-1, qty=1.0, price=110.0, fee=1.0, liquidity="taker")
    portfolio.apply_fill(buy)
    portfolio.apply_fill(sell)
    assert round(portfolio.cash, 2) == 1008.0
    assert round(portfolio.position.realized_pnl, 2) == 8.0


def test_replay_integration(tmp_path):
    lake_root = tmp_path / "lake"
    trades_path = lake_root / "dataset=trades" / "symbol=BTCUSDT" / "date=2025-01-01"
    depth_path = lake_root / "dataset=bookDepth" / "symbol=BTCUSDT" / "date=2025-01-01"
    trades_path.mkdir(parents=True, exist_ok=True)
    depth_path.mkdir(parents=True, exist_ok=True)

    base_ts = int(datetime(2025, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
    trades = pl.DataFrame(
        {
            "ts": [base_ts + 1_000, base_ts + 2_000],
            "price": [100.0, 101.0],
            "qty": [1.0, 1.0],
            "side": [-1, 1],
        }
    )
    depth = pl.DataFrame(
        {
            "ts": [base_ts + 900, base_ts + 2_100],
            "bid_px_1": [99.0, 100.0],
            "bid_qty_1": [2.0, 2.0],
            "ask_px_1": [101.0, 102.0],
            "ask_qty_1": [2.0, 2.0],
        }
    )
    trades.write_parquet(trades_path / "part-0000.parquet")
    depth.write_parquet(depth_path / "part-0000.parquet")

    settings = Settings(
        data_root=tmp_path,
        raw_root=tmp_path / "raw",
        lake_root=lake_root,
        cache_root=tmp_path / "cache",
    )

    strategy_code = """
state = {"did_buy": False}

def on_trade(event, market, portfolio, orders):
    if not state["did_buy"]:
        orders.buy_market(1.0)
        state["did_buy"] = True
    elif portfolio.position.qty > 0:
        orders.sell_market(1.0)
"""

    start_ms = base_ts + 500
    end_ms = base_ts + 3_000
    stats = estimate_event_counts(settings, "BTCUSDT", start_ms, end_ms)
    trades_iter = iter_trade_events(settings, "BTCUSDT", start_ms, end_ms)
    snapshots_iter = iter_snapshot_events(settings, "BTCUSDT", start_ms, end_ms)

    config = ReplayConfig(
        symbol="BTCUSDT",
        start_ts=start_ms,
        end_ts=end_ms,
        bar_interval_ms=60_000,
    )
    engine = MarketReplayEngine(
        config,
        trades_iter,
        snapshots_iter,
        stats=stats,
        strategy=load_python_strategy(strategy_code),
    )
    result = engine.run()
    assert result.events_processed > 0
    assert len(result.blotter) > 0
