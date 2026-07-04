import math
from dataclasses import replace

from bmxbt.engine.replay.engine import MarketReplayEngine, load_python_strategy
from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.models import FillModel, MarketFillModel, OrderType, ReplayConfig, TradeEvent
from bmxbt.engine.replay.portfolio import PortfolioState


def _base_config(
    fill_model: FillModel = FillModel.CONSERVATIVE,
    queue_alpha: float = 0.5,
    deterministic: bool = True,
    bar_interval_ms: int = 60_000,
) -> ReplayConfig:
    return ReplayConfig(
        symbol="BTCUSDT",
        start_ts=0,
        end_ts=10_000,
        fees_bps=2.0,
        fill_model=fill_model,
        queue_alpha=queue_alpha,
        latency_ms=0,
        seed=42,
        deterministic=deterministic,
        bar_interval_ms=bar_interval_ms,
    )


def test_market_order_vwap_fill() -> None:
    market = MarketState()
    market.update_snapshot(
        0,
        bids=[BookLevel(price=99.0, qty=1.0)],
        asks=[BookLevel(price=100.0, qty=1.0), BookLevel(price=101.0, qty=1.0)],
    )
    cfg = _base_config()
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.5, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert report.fills
    fill = report.fills[0]
    expected = (100.0 * 1.0 + 101.0 * 0.5) / 1.5
    assert math.isclose(fill.price, expected, rel_tol=1e-6)
    assert math.isclose(fill.qty, 1.5, rel_tol=1e-6)


def test_market_fill_top_and_mid() -> None:
    market = MarketState()
    market.update_snapshot(
        0,
        bids=[BookLevel(price=99.0, qty=1.0)],
        asks=[BookLevel(price=101.0, qty=1.0)],
    )
    cfg = _base_config()
    cfg = replace(cfg, market_fill=MarketFillModel.TOP)
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.0, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert report.fills
    assert math.isclose(report.fills[0].price, 101.0, rel_tol=1e-6)

    cfg = replace(cfg, market_fill=MarketFillModel.MID)
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.0, OrderType.MARKET, None, ts=0)
    report = engine.on_snapshot(0)
    assert report.fills
    assert math.isclose(report.fills[0].price, 100.0, rel_tol=1e-6)


def test_limit_fill_optimistic() -> None:
    market = MarketState()
    market.update_snapshot(
        0, bids=[BookLevel(price=100.0, qty=1.0)], asks=[BookLevel(price=101.0, qty=1.0)]
    )
    cfg = _base_config(FillModel.OPTIMISTIC)
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.0, OrderType.LIMIT, 100.0, ts=0)
    engine.on_snapshot(0)
    report = engine.on_trade(100.0, 0.4, -1, ts=1)
    assert report.fills
    assert math.isclose(report.fills[0].qty, 0.4, rel_tol=1e-6)


def test_limit_fill_conservative() -> None:
    market = MarketState()
    market.update_snapshot(
        0, bids=[BookLevel(price=100.0, qty=1.0)], asks=[BookLevel(price=101.0, qty=1.0)]
    )
    cfg = _base_config(FillModel.CONSERVATIVE, queue_alpha=0.5)
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.0, OrderType.LIMIT, 100.0, ts=0)
    engine.on_snapshot(0)
    report = engine.on_trade(100.0, 1.0, -1, ts=1)
    assert report.fills == []
    report = engine.on_trade(100.0, 1.0, -1, ts=2)
    assert report.fills
    assert math.isclose(report.fills[0].qty, 1.0, rel_tol=1e-6)


def test_limit_fill_probabilistic_deterministic_scaled() -> None:
    # deterministic=True (the reproducible default) fills the scaled quantity with no RNG.
    market = MarketState()
    market.update_snapshot(
        0, bids=[BookLevel(price=100.0, qty=0.0)], asks=[BookLevel(price=101.0, qty=1.0)]
    )
    cfg = _base_config(FillModel.PROBABILISTIC, queue_alpha=0.0, deterministic=True)
    engine = ExecutionEngine(cfg, market)
    engine.place_order(1, 1.0, OrderType.LIMIT, 100.0, ts=0)
    engine.on_snapshot(0)
    report = engine.on_trade(100.0, 0.5, -1, ts=1)
    assert report.fills
    assert math.isclose(report.fills[0].qty, 0.25, rel_tol=1e-6)


def test_limit_fill_probabilistic_stochastic_seed_reproducible() -> None:
    # deterministic=False draws the seeded RNG gate; identical seed reproduces exactly.
    def run(seed: int):
        market = MarketState()
        market.update_snapshot(
            0, bids=[BookLevel(price=100.0, qty=0.0)], asks=[BookLevel(price=101.0, qty=1.0)]
        )
        cfg = replace(
            _base_config(FillModel.PROBABILISTIC, queue_alpha=0.0, deterministic=False),
            seed=seed,
        )
        engine = ExecutionEngine(cfg, market)
        engine.place_order(1, 1.0, OrderType.LIMIT, 100.0, ts=0)
        engine.on_snapshot(0)
        out = []
        for i in range(1, 6):
            out.extend(engine.on_trade(100.0, 0.2, -1, ts=i).fills)
        return tuple(round(f.qty, 6) for f in out)

    assert run(42) == run(42)


def test_portfolio_fee_and_pnl() -> None:
    portfolio = PortfolioState(cash=1000.0)
    fill_buy = {"order_id": "1", "ts": 0, "side": 1, "qty": 1.0, "price": 100.0, "fee": 1.0, "liquidity": "taker"}
    fill_sell = {"order_id": "2", "ts": 1, "side": -1, "qty": 1.0, "price": 110.0, "fee": 1.0, "liquidity": "taker"}
    from bmxbt.engine.replay.models import Fill

    portfolio.apply_fill(Fill(**fill_buy))
    update = portfolio.apply_fill(Fill(**fill_sell))
    assert math.isclose(update["realized_pnl"], 8.0, rel_tol=1e-6)
    assert math.isclose(portfolio.fees_paid, 2.0, rel_tol=1e-6)


def test_replay_engine_integration() -> None:
    trades = iter(
        [
            TradeEvent(ts=0, price=100.0, qty=1.0, side=1),
            TradeEvent(ts=60_000, price=101.0, qty=1.0, side=-1),
            TradeEvent(ts=120_000, price=102.0, qty=1.0, side=-1),
            TradeEvent(ts=180_000, price=103.0, qty=1.0, side=1),
        ]
    )
    snapshots = iter([])
    strategy_source = """
def on_bar(bar, market, portfolio, orders):
    if bar["ts"] == 0:
        orders.buy_market(1)
    if bar["ts"] == 60000:
        orders.sell_market(1)
"""
    cfg = replace(_base_config(bar_interval_ms=60_000), on_empty_book="last_price")
    engine = MarketReplayEngine(cfg, trades, snapshots, strategy=load_python_strategy(strategy_source))
    result = engine.run()
    assert result.blotter
    assert result.trades
    assert result.metrics
