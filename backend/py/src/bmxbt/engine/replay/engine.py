from __future__ import annotations

from dataclasses import dataclass
import inspect
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from bmxbt.engine.replay.event_stream import EventStreamStats, merge_event_stream, merge_funding_events
from bmxbt.engine.replay.execution import ExecutionEngine
from bmxbt.engine.replay.market_state import BookLevel, MarketState
from bmxbt.engine.replay.metrics import compute_replay_metrics
from bmxbt.engine.replay.models import Fill, FundingEvent, OrderType, ReplayConfig, SnapshotEvent, TradeEvent
from bmxbt.engine.replay.perf import PerfTracker
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.engine.replay.recorder import ReplayRecorder
from bmxbt.risk.engine import RealTimeRiskEngine
from bmxbt.risk.models import RiskLimits


@dataclass
class ReplayResult:
    equity: List[Dict[str, float]]
    blotter: List[Dict[str, float]]
    trades: List[Dict[str, float]]
    positions: List[Dict[str, float]]
    risk_events: List[Dict[str, Any]]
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
        funding: Optional[Iterator[FundingEvent]] = None,
    ) -> None:
        self.config = config
        self.market = MarketState(ts=config.start_ts)
        self.portfolio = PortfolioState(cash=100_000.0)
        self.execution = ExecutionEngine(config, self.market)
        self.recorder = ReplayRecorder(max_equity_points=config.max_equity_points)
        self._strategy = strategy
        self._perf = perf
        self._orders_api = OrdersAPI(self)
        merged = merge_event_stream(trades, snapshots)
        self._events = merge_funding_events(merged, funding) if funding is not None else merged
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
        self._risk: Optional[RealTimeRiskEngine] = None
        if bool(getattr(config, "risk_enabled", False)) or bool(getattr(config, "risk_limits", {})):
            limits_cfg = dict(getattr(config, "risk_limits", {}) or {})
            if "max_leverage" not in limits_cfg:
                limits_cfg["max_leverage"] = float(getattr(config, "max_leverage", 1.0) or 1.0)
            self._risk = RealTimeRiskEngine(RiskLimits.from_dict(limits_cfg))

    def _reference_price(self, side: int, explicit_price: Optional[float]) -> float:
        ref_price = explicit_price
        if not ref_price or ref_price <= 0:
            ref_price = (
                (self.market.best_ask if side > 0 else self.market.best_bid)
                or self.market.last_price
                or self.market.mid
                or 0.0
            )
        return float(ref_price or 0.0)

    def _emit_risk_event(self, event_type: str, reason: str, **payload: Any) -> None:
        self.recorder.record_risk_event(
            {
                "ts": int(self.market.ts),
                "type": str(event_type),
                "reason": str(reason),
                "mode": self._risk.state.mode.value if self._risk else "disabled",
                **payload,
            }
        )

    def _enforce_risk_mode(self) -> None:
        if not self._risk or not self._risk.should_cancel_orders():
            return
        cancelled = self.execution.cancel_all_orders(self.market.ts)
        if cancelled > 0:
            self._emit_risk_event(
                "cancel_all_orders",
                self._risk.state.last_mode_reason or "risk_mode",
                cancelled_orders=int(cancelled),
            )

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
        requested_qty = float(qty)
        if requested_qty <= 0:
            return ""

        adjusted_qty = requested_qty
        ref_price = self._reference_price(side, price)
        if self._risk:
            equity = self.portfolio.mark(ref_price if ref_price > 0 else (self.market.last_price or self.market.mid or 0.0))
            decision = self._risk.evaluate_pre_trade(
                ts=int(self.market.ts),
                side=int(side),
                qty=float(adjusted_qty),
                order_type=order_type.value,
                limit_price=float(price) if price is not None else None,
                reference_price=float(ref_price),
                position_qty=float(self.portfolio.position.qty),
                equity=float(equity),
            )
            if not decision.allowed:
                self._emit_risk_event(
                    "order_rejected",
                    decision.reason,
                    side=int(side),
                    requested_qty=float(requested_qty),
                )
                return ""
            adjusted_qty = float(decision.approved_qty)
            if decision.clipped:
                self._emit_risk_event(
                    "order_clipped",
                    decision.reason,
                    side=int(side),
                    requested_qty=float(requested_qty),
                    approved_qty=float(adjusted_qty),
                )

        capped_qty = self._cap_order_qty(side, adjusted_qty, price)
        if capped_qty <= 0:
            if self._risk:
                self._emit_risk_event(
                    "order_rejected",
                    "leverage_or_position_cap",
                    side=int(side),
                    requested_qty=float(adjusted_qty),
                )
            return ""
        order = self.execution.place_order(side, capped_qty, order_type, price, self.market.ts)
        if self._risk:
            self._risk.on_order_accepted(int(self.market.ts))
        return order.order_id

    def cancel_order(self, order_id: str) -> bool:
        return self.execution.cancel_order(order_id, self.market.ts)

    def replace_order(self, order_id: str, qty: Optional[float], price: Optional[float]) -> Optional[object]:
        return self.execution.replace_order(order_id, qty, price, self.market.ts)

    def _cap_order_qty(self, side: int, qty: float, price: Optional[float]) -> float:
        max_leverage = getattr(self.config, "max_leverage", None)
        if not max_leverage or max_leverage <= 0:
            return qty
        ref_price = price
        if not ref_price or ref_price <= 0:
            ref_price = (
                (self.market.best_ask if side > 0 else self.market.best_bid)
                or self.market.last_price
                or self.market.mid
                or 0.0
            )
        if ref_price <= 0:
            return qty if self.portfolio.position.qty * side < 0 else 0.0
        equity = self.portfolio.mark(ref_price)
        if equity <= 0:
            return qty if self.portfolio.position.qty * side < 0 else 0.0
        max_pos_qty = max(equity * max_leverage / ref_price, 0.0)
        pos_qty = self.portfolio.position.qty
        if pos_qty * side < 0:
            closing_qty = min(abs(pos_qty), qty)
            remaining_qty = qty - closing_qty
            if remaining_qty <= 0:
                return closing_qty
            allowed_open = max_pos_qty
            remaining_qty = min(remaining_qty, allowed_open)
            return closing_qty + remaining_qty
        allowed = max_pos_qty - abs(pos_qty)
        if allowed <= 0:
            return 0.0
        return min(qty, allowed)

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
        if self._risk:
            prior_mode = self._risk.state.mode
            self._risk.on_equity(ts=int(ts), equity=float(equity))
            if self._risk.state.mode != prior_mode:
                self._emit_risk_event(
                    "mode_change",
                    self._risk.state.last_mode_reason or "mode_change",
                    previous_mode=prior_mode.value,
                    next_mode=self._risk.state.mode.value,
                    drawdown_pct=float(self._risk.state.current_drawdown_pct),
                    realized_vol_bps=float(self._risk.state.realized_vol_bps),
                    toxicity_score=float(self._risk.state.toxicity_score),
                )
            self._enforce_risk_mode()
        self.recorder.record_equity(ts, equity, drawdown)
        self.recorder.record_position(
            ts,
            self.portfolio.position.qty,
            self.portfolio.position.avg_price,
            self.portfolio.position.unrealized_pnl,
        )
        if emit:
            emit({"type": "equity", "data": {"ts": ts, "equity": equity, "drawdown": drawdown}})

    def _fill_model_level(self) -> str:
        """Execution-realism level recorded per run (AUDIT.md Phase 5 / Phase 15).

        The event replay is at least print-cross realism; a depth-walk market fill
        with a participation cap and no infinite-liquidity fallback is L2. L0 (bar
        next-open) is the vectorized bar path and L3 (queue simulation) is not yet
        implemented.
        """
        return {
            "depth": "L2_depth_walk",
            "top": "L1_top_of_book",
            "mid": "L1_mid",
        }.get(self.config.market_fill.value, "L1")

    def _maybe_liquidate(self, ts: int) -> None:
        rate = getattr(self.config, "maintenance_margin_rate", 0.0)
        if not rate or rate <= 0:
            return
        qty = self.portfolio.position.qty
        if qty == 0:
            return
        mark = self.market.last_price or self.market.mid or 0.0
        if mark <= 0:
            return
        equity = self.portfolio.mark(mark)
        maintenance = rate * abs(qty) * mark
        if equity >= maintenance:
            return
        # Maintenance-margin breach: force-close the whole position at the mark,
        # worsened by the liquidation penalty (a taker exit through the pipeline).
        penalty = max(getattr(self.config, "liquidation_penalty_bps", 0.0), 0.0) / 10_000.0
        close_side = -1 if qty > 0 else 1
        fill_px = mark * (1 - penalty) if close_side < 0 else mark * (1 + penalty)
        fee_bps = (
            self.config.taker_fee_bps
            if self.config.taker_fee_bps is not None
            else self.config.fees_bps
        )
        fee = fill_px * abs(qty) * fee_bps / 10_000.0
        fill = Fill(
            order_id="LIQUIDATION",
            ts=ts,
            side=close_side,
            qty=abs(qty),
            price=fill_px,
            fee=fee,
            liquidity="taker",
        )
        self._record_fill(fill)
        self.execution.cancel_all_orders(ts)
        self.recorder.record_risk_event(
            {
                "ts": int(ts),
                "type": "liquidation",
                "reason": "maintenance_margin",
                "mark": float(mark),
                "equity": float(equity),
                "maintenance": float(maintenance),
                "closed_qty": float(abs(qty)),
                "penalty_bps": float(getattr(self.config, "liquidation_penalty_bps", 0.0)),
            }
        )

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
        # After a gap the next trade belongs to its own interval, not to the one after the last.
        self._bar_state = {
            "ts": trade.ts - (trade.ts % self._bar_interval_ms),
            "open": trade.price,
            "high": trade.price,
            "low": trade.price,
            "close": trade.price,
            "volume": trade.qty,
        }
        self._next_bar_ts = self._bar_state["ts"] + self._bar_interval_ms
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
            if self._risk:
                spread_bps = 0.0
                mid = self.market.mid
                if mid and mid > 0 and self.market.spread is not None:
                    spread_bps = float(self.market.spread / mid * 10_000.0)
                prior_mode = self._risk.state.mode
                self._risk.on_market(
                    ts=int(event.ts),
                    price=float(self.market.last_price or mid or 0.0),
                    spread_bps=float(spread_bps),
                    imbalance=float(self.market.imbalance or 0.0),
                    trade_qty=0.0,
                )
                if self._risk.state.mode != prior_mode:
                    self._emit_risk_event(
                        "mode_change",
                        self._risk.state.last_mode_reason or "mode_change",
                        previous_mode=prior_mode.value,
                        next_mode=self._risk.state.mode.value,
                    )
                self._enforce_risk_mode()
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
            if self._risk:
                spread_bps = 0.0
                mid = self.market.mid
                if mid and mid > 0 and self.market.spread is not None:
                    spread_bps = float(self.market.spread / mid * 10_000.0)
                prior_mode = self._risk.state.mode
                self._risk.on_market(
                    ts=int(event.ts),
                    price=float(event.price),
                    spread_bps=float(spread_bps),
                    imbalance=float(self.market.imbalance or 0.0),
                    trade_qty=float(event.qty),
                )
                if self._risk.state.mode != prior_mode:
                    self._emit_risk_event(
                        "mode_change",
                        self._risk.state.last_mode_reason or "mode_change",
                        previous_mode=prior_mode.value,
                        next_mode=self._risk.state.mode.value,
                    )
                self._enforce_risk_mode()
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
        elif isinstance(event, FundingEvent):
            self.market.ts = event.ts
            mark = self.market.last_price or self.market.mid or 0.0
            payment = self.portfolio.apply_funding(event.rate, mark)
            emit_payload(
                {
                    "type": "funding",
                    "data": {"ts": event.ts, "rate": event.rate, "mark": mark, "payment": payment},
                }
            )
        self._events_processed += 1
        self._maybe_liquidate(self.market.ts)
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
        if self._risk:
            prior_mode = self._risk.state.mode
            self._risk.on_equity(ts=int(self.market.ts), equity=float(equity))
            if self._risk.state.mode != prior_mode:
                self._emit_risk_event(
                    "mode_change",
                    self._risk.state.last_mode_reason or "mode_change",
                    previous_mode=prior_mode.value,
                    next_mode=self._risk.state.mode.value,
                )
            self._enforce_risk_mode()
        self.recorder.record_equity(self.market.ts, equity, drawdown)
        trades = build_trades_from_fills(self.recorder.blotter)
        tf_ms = self._bar_interval_ms or 60_000
        metrics = compute_replay_metrics(self.recorder.equity_points, trades, self.recorder.positions, tf_ms)
        metrics["funding_paid"] = float(self.portfolio.funding_paid)
        metrics["liquidations"] = sum(
            1 for event in self.recorder.risk_events if event.get("type") == "liquidation"
        )
        metrics["fill_model_level"] = self._fill_model_level()
        return ReplayResult(
            equity=self.recorder.equity_points,
            blotter=self.recorder.blotter,
            trades=trades,
            positions=self.recorder.positions,
            risk_events=self.recorder.risk_events,
            metrics=metrics,
            events_processed=self._events_processed,
        )


def build_trades_from_fills(fills: List[Dict[str, float]]) -> List[Dict[str, float]]:
    trades: List[Dict[str, float]] = []
    pos_qty = 0.0
    avg_price = 0.0
    entry_ts: Optional[int] = None
    entry_fee = 0.0

    def _side_to_int(value: object) -> int:
        if isinstance(value, (int, float)):
            return 1 if value > 0 else -1
        text = str(value).upper()
        if text in {"BUY", "LONG", "1"}:
            return 1
        return -1

    for fill in fills:
        qty = float(fill.get("qty", 0.0) or 0.0)
        if qty <= 0:
            continue
        side = _side_to_int(fill.get("side"))
        price = float(fill.get("price", 0.0) or 0.0)
        fee = float(fill.get("fee", 0.0) or 0.0)

        if pos_qty == 0 or pos_qty * side > 0:
            total_qty = abs(pos_qty) + qty
            if total_qty > 0:
                avg_price = (abs(pos_qty) * avg_price + qty * price) / total_qty
            pos_qty += side * qty
            if entry_ts is None:
                entry_ts = int(fill.get("ts", 0) or 0)
            entry_fee += fee
            continue

        closing_qty = min(abs(pos_qty), qty)
        direction = 1 if pos_qty > 0 else -1
        fee_alloc = entry_fee * (closing_qty / abs(pos_qty)) if abs(pos_qty) > 0 else 0.0
        exit_fee = fee * (closing_qty / qty) if qty > 0 else 0.0
        pnl = (price - avg_price) * closing_qty * direction
        pnl -= fee_alloc + exit_fee
        trades.append(
            {
                "ts_entry": entry_ts or int(fill.get("ts", 0) or 0),
                "ts_exit": int(fill.get("ts", 0) or 0),
                "side": "long" if direction > 0 else "short",
                "entry_price": avg_price,
                "exit_price": price,
                "qty": closing_qty,
                "pnl": pnl,
            }
        )
        entry_fee -= fee_alloc
        pos_qty += side * closing_qty
        remaining = qty - closing_qty
        if abs(pos_qty) < 1e-9:
            pos_qty = 0.0
            avg_price = 0.0
            entry_ts = None
            entry_fee = 0.0
        if remaining > 0:
            pos_qty = side * remaining
            avg_price = price
            entry_ts = int(fill.get("ts", 0) or 0)
            entry_fee = fee - exit_fee
    return trades
