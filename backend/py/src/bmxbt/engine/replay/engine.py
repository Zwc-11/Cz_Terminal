from __future__ import annotations

from dataclasses import dataclass
import inspect
import time
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional

from bmxbt.engine.replay.event_stream import EventStreamStats, merge_event_stream
from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.metrics import compute_replay_metrics
from bmxbt.engine.replay.models import Fill, OrderType, ReplayConfig, SnapshotEvent, TradeEvent
from bmxbt.engine.replay.perf import PerfTracker
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.engine.replay.recorder import ReplayRecorder


@dataclass
class ReplayResult:
    equity: List[Dict[str, float]]
    blotter: List[Dict[str, float]]
    trades: List[Dict[str, float]]
    positions: List[Dict[str, float]]
    metrics: Dict[str, float]
    events_processed: int


class OrdersAPI:
    def __init__(self, engine: "MarketReplayEngine"):
        self._engine = engine

    def buy_market(self, qty: float) -> str:
        return self._engine.place_order(1, qty, OrderType.MARKET, None)

    def sell_market(self, qty: float) -> str:
        return self._engine.place_order(-1, qty, OrderType.MARKET, None)

    def buy_limit(self, qty: float, price: float) -> str:
        return self._engine.place_order(1, qty, OrderType.LIMIT, price)

    def sell_limit(self, qty: float, price: float) -> str:
        return self._engine.place_order(-1, qty, OrderType.LIMIT, price)

    def cancel(self, order_id: str) -> bool:
        return self._engine.cancel_order(order_id)

    def replace(self, order_id: str, qty: Optional[float] = None, price: Optional[float] = None) -> bool:
        return self._engine.replace_order(order_id, qty, price) is not None


class StrategyAdapter:
    def __init__(self, env: Dict[str, Any]):
        self._env = env
        self.on_trade = env.get("on_trade")
        self.on_snapshot = env.get("on_snapshot")
        self.on_bar = env.get("on_bar")
        self.on_init = env.get("on_init")
        self._sig_cache: Dict[Callable[..., Any], Optional[inspect.Signature]] = {}

    def _call(self, fn: Callable[..., Any], args: List[Any]) -> None:
        try:
            sig = self._sig_cache.get(fn)
            if sig is None:
                sig = inspect.signature(fn)
                self._sig_cache[fn] = sig
        except (TypeError, ValueError):
            fn(*args)
            return

        params = list(sig.parameters.values())
        if not params:
            fn()
            return
        if any(param.kind == param.VAR_POSITIONAL for param in params):
            fn(*args)
            return

        positional = [
            param
            for param in params
            if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
        ]
        max_args = len(positional)
        if max_args <= 0:
            fn()
            return
        fn(*args[:max_args])

    def _call_bar(
        self,
        fn: Callable[..., Any],
        bar: Dict[str, Any],
        market: MarketState,
        portfolio: PortfolioState,
        orders: OrdersAPI,
        bars_history: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        try:
            sig = self._sig_cache.get(fn)
            if sig is None:
                sig = inspect.signature(fn)
                self._sig_cache[fn] = sig
        except (TypeError, ValueError):
            return fn(bar, market, portfolio, orders)

        params = list(sig.parameters.values())
        if any(param.kind == param.VAR_POSITIONAL for param in params):
            return fn(bar, market, portfolio, orders)

        positional = [
            param
            for param in params
            if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD)
        ]
        max_args = len(positional)
        if max_args <= 1:
            if bars_history is not None:
                return fn(bars_history)
            else:
                return fn(bar)
            return None
        return fn(bar, market, portfolio, orders)

    def initialize(self, market: MarketState, portfolio: PortfolioState, orders: OrdersAPI) -> None:
        if callable(self.on_init):
            self._call(self.on_init, [market, portfolio, orders])

    def handle_trade(self, event: TradeEvent, market: MarketState, portfolio: PortfolioState, orders: OrdersAPI) -> None:
        if callable(self.on_trade):
            self._call(self.on_trade, [event, market, portfolio, orders])

    def handle_snapshot(self, event: SnapshotEvent, market: MarketState, portfolio: PortfolioState, orders: OrdersAPI) -> None:
        if callable(self.on_snapshot):
            self._call(self.on_snapshot, [event, market, portfolio, orders])

    def handle_bar(
        self,
        bar: Dict[str, Any],
        market: MarketState,
        portfolio: PortfolioState,
        orders: OrdersAPI,
        bars_history: Optional[List[Dict[str, Any]]] = None,
    ) -> Any:
        if callable(self.on_bar):
            return self._call_bar(self.on_bar, bar, market, portfolio, orders, bars_history)
        return None


def load_python_strategy(source: str, params: Optional[Dict[str, Any]] = None) -> StrategyAdapter:
    env: Dict[str, Any] = {}
    if params:
        env.update(params)
        env["params"] = params
    exec(source, env)
    return StrategyAdapter(env)


class MarketReplayEngine:
    def __init__(
        self,
        config: ReplayConfig,
        trades: Iterator[TradeEvent],
        snapshots: Iterator[SnapshotEvent],
        stats: Optional[EventStreamStats] = None,
        strategy: Optional[StrategyAdapter] = None,
        perf: Optional[PerfTracker] = None,
    ) -> None:
        self.config = config
        self.market = MarketState(ts=config.start_ts)
        self.portfolio = PortfolioState(cash=100_000.0)
        self.execution = ExecutionEngine(config, self.market)
        self.recorder = ReplayRecorder(max_equity_points=config.max_equity_points)
        self._strategy = strategy
        self._perf = perf
        self._orders_api = OrdersAPI(self)
        self._events = merge_event_stream(trades, snapshots)
        self._events_processed = 0
        self._cancelled = False
        self._bar_interval_ms = config.bar_interval_ms
        self._bar_state: Optional[Dict[str, Any]] = None
        self._next_bar_ts = None
        self._bars: List[Dict[str, Any]] = []
        progress_interval_ms = getattr(config, "progress_interval_ms", 200)
        self._progress_interval_s = max(progress_interval_ms / 1000.0, 0.05)
        self._last_progress_emit = time.perf_counter()
        self._equity_stride = self._compute_equity_stride(stats)
        self._last_equity_ts = None

    def _compute_equity_stride(self, stats: Optional[EventStreamStats]) -> int:
        if not stats:
            return 200
        total = stats.trades + stats.snapshots
        if total <= 0:
            return 200
        return max(total // max(self.config.max_equity_points, 1), 1)

    def cancel(self) -> None:
        self._cancelled = True

    def place_order(self, side: int, qty: float, order_type: OrderType, price: Optional[float]) -> str:
        order = self.execution.place_order(side, qty, order_type, price, self.market.ts)
        return order.order_id

    def cancel_order(self, order_id: str) -> bool:
        return self.execution.cancel_order(order_id, self.market.ts)

    def replace_order(self, order_id: str, qty: Optional[float], price: Optional[float]) -> Optional[object]:
        return self.execution.replace_order(order_id, qty, price, self.market.ts)

    def _record_fill(self, fill: Fill) -> Dict[str, float]:
        update = self.portfolio.apply_fill(fill)
        side = "BUY" if fill.side > 0 else "SELL"
        return self.recorder.record_fill(
            fill.ts,
            side,
            fill.qty,
            fill.price,
            fill.fee,
            update["pnl"],
            update["position"],
        )

    def _apply_strategy_result(self, result: Any) -> None:
        if not result:
            return
        orders: List[Dict[str, Any]] = []
        if isinstance(result, dict):
            orders = [result]
        elif isinstance(result, list):
            orders = [item for item in result if isinstance(item, dict)]
        for order in orders:
            side_raw = str(order.get("side", "")).lower()
            if side_raw in {"buy", "long", "1"}:
                side = 1
            elif side_raw in {"sell", "short", "-1"}:
                side = -1
            else:
                continue
            qty = float(order.get("qty", 0))
            if qty <= 0:
                continue
            order_type = str(order.get("type", "market")).lower()
            price = order.get("price")
            if order_type == "limit" and price is not None:
                self.place_order(side, qty, OrderType.LIMIT, float(price))
            else:
                self.place_order(side, qty, OrderType.MARKET, None)

    def _maybe_record_equity(
        self, ts: int, emit: Optional[Callable[[Dict[str, Any]], None]] = None
    ) -> None:
        if self._events_processed % self._equity_stride != 0:
            return
        price = self.market.last_price or self.market.mid or 0.0
        equity = self.portfolio.mark(price)
        if self._last_equity_ts == ts:
            return
        self._last_equity_ts = ts
        drawdown = None
        if self.recorder.equity_points:
            peak = max(point["equity"] for point in self.recorder.equity_points)
            if peak > 0:
                drawdown = (equity - peak) / peak
        self.recorder.record_equity(ts, equity, drawdown)
        self.recorder.record_position(
            ts,
            self.portfolio.position.qty,
            self.portfolio.position.avg_price,
            self.portfolio.position.unrealized_pnl,
        )
        if emit:
            emit({"type": "equity", "data": {"ts": ts, "equity": equity, "drawdown": drawdown}})

    def _update_bar(self, trade: TradeEvent) -> Optional[Dict[str, Any]]:
        if not self._bar_interval_ms:
            return None
        if self._bar_state is None:
            self._bar_state = {
                "ts": trade.ts - (trade.ts % self._bar_interval_ms),
                "open": trade.price,
                "high": trade.price,
                "low": trade.price,
                "close": trade.price,
                "volume": trade.qty,
            }
            self._next_bar_ts = self._bar_state["ts"] + self._bar_interval_ms
            return None
        if trade.ts < self._next_bar_ts:
            self._bar_state["high"] = max(self._bar_state["high"], trade.price)
            self._bar_state["low"] = min(self._bar_state["low"], trade.price)
            self._bar_state["close"] = trade.price
            self._bar_state["volume"] += trade.qty
            return None
        bar = self._bar_state
        self._bar_state = {
            "ts": self._next_bar_ts,
            "open": trade.price,
            "high": trade.price,
            "low": trade.price,
            "close": trade.price,
            "volume": trade.qty,
        }
        self._next_bar_ts += self._bar_interval_ms
        return bar

    def _handle_event(self, event: object, emit: Optional[Callable[[Dict[str, Any]], None]]) -> None:
        start = time.perf_counter()
        strategy_time = 0.0
        sink_time = 0.0

        def emit_payload(payload: Dict[str, Any]) -> None:
            nonlocal sink_time
            if not emit:
                return
            t0 = time.perf_counter()
            emit(payload)
            sink_time += time.perf_counter() - t0

        if isinstance(event, SnapshotEvent):
            bids = [BookLevel(price=p, qty=q) for p, q in event.bids]
            asks = [BookLevel(price=p, qty=q) for p, q in event.asks]
            self.market.update_snapshot(event.ts, bids, asks)
            report = self.execution.on_snapshot(event.ts)
            for fill in report.fills:
                row = self._record_fill(fill)
                emit_payload({"type": "fill", "data": row})
            if self._strategy:
                t0 = time.perf_counter()
                self._strategy.handle_snapshot(event, self.market, self.portfolio, self._orders_api)
                strategy_time += time.perf_counter() - t0
        elif isinstance(event, TradeEvent):
            self.market.update_trade(event.ts, event.price, event.qty, event.side)
            report = self.execution.on_trade(event.price, event.qty, event.side, event.ts)
            for fill in report.fills:
                row = self._record_fill(fill)
                emit_payload({"type": "fill", "data": row})
            if self._strategy:
                t0 = time.perf_counter()
                self._strategy.handle_trade(event, self.market, self.portfolio, self._orders_api)
                strategy_time += time.perf_counter() - t0
            bar = self._update_bar(event)
            if bar:
                self._bars.append(bar)
                if self._strategy:
                    t0 = time.perf_counter()
                    result = self._strategy.handle_bar(
                        bar,
                        self.market,
                        self.portfolio,
                        self._orders_api,
                        self._bars,
                    )
                    self._apply_strategy_result(result)
                    strategy_time += time.perf_counter() - t0
            if bar:
                emit_payload({"type": "bar", "data": bar})
        self._events_processed += 1
        self._maybe_record_equity(self.market.ts, emit=emit_payload if emit else None)
        now = time.perf_counter()
        if emit and (now - self._last_progress_emit) >= self._progress_interval_s:
            emit_payload({"type": "progress", "events": self._events_processed, "ts": self.market.ts})
            self._last_progress_emit = now

        if self._perf:
            if self._events_processed % 5000 == 0:
                self._perf.sample_rss()
            total = time.perf_counter() - start
            replay_time = max(total - strategy_time - sink_time, 0.0)
            self._perf.mark_strategy(strategy_time)
            self._perf.mark_sink(sink_time)
            self._perf.mark_replay(replay_time)
            self._perf.events_processed = self._events_processed

    def step(self, max_events: int, emit: Optional[Callable[[Dict[str, Any]], None]] = None) -> int:
        processed = 0
        while processed < max_events:
            if self._cancelled:
                break
            try:
                event = next(self._events)
            except StopIteration:
                break
            self._handle_event(event, emit)
            processed += 1
        return processed

    def run(self, emit: Optional[Callable[[Dict[str, Any]], None]] = None) -> ReplayResult:
        if self._strategy:
            self._strategy.initialize(self.market, self.portfolio, self._orders_api)

        for event in self._events:
            if self._cancelled:
                break
            self._handle_event(event, emit)

        price = self.market.last_price or self.market.mid or 0.0
        equity = self.portfolio.mark(price)
        drawdown = None
        if self.recorder.equity_points:
            peak = max(point["equity"] for point in self.recorder.equity_points)
            if peak > 0:
                drawdown = (equity - peak) / peak
        self.recorder.record_equity(self.market.ts, equity, drawdown)
        trades = build_trades_from_fills(self.recorder.blotter)
        tf_ms = self._bar_interval_ms or 60_000
        metrics = compute_replay_metrics(self.recorder.equity_points, trades, self.recorder.positions, tf_ms)
        return ReplayResult(
            equity=self.recorder.equity_points,
            blotter=self.recorder.blotter,
            trades=trades,
            positions=self.recorder.positions,
            metrics=metrics,
            events_processed=self._events_processed,
        )


def build_trades_from_fills(fills: List[Dict[str, float]]) -> List[Dict[str, float]]:
    trades: List[Dict[str, float]] = []
    open_fill: Optional[Dict[str, float]] = None
    for fill in fills:
        if open_fill is None:
            open_fill = fill
            continue
        entry = open_fill
        exit_fill = fill
        side = "long" if entry["side"] == "BUY" else "short"
        direction = 1 if side == "long" else -1
        qty = min(entry["qty"], exit_fill["qty"])
        pnl = (exit_fill["price"] - entry["price"]) * qty * direction
        pnl -= entry["fee"] + exit_fill["fee"]
        trades.append(
            {
                "ts_entry": entry["ts"],
                "ts_exit": exit_fill["ts"],
                "side": side,
                "entry_price": entry["price"],
                "exit_price": exit_fill["price"],
                "qty": qty,
                "pnl": pnl,
            }
        )
        open_fill = None
    return trades
