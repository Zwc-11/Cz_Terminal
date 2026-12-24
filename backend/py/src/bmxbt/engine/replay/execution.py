from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple

from bmxbt.engine.replay.market_state import MarketState
from bmxbt.engine.replay.models import (
    Fill,
    FillModel,
    MarketFillModel,
    Order,
    OrderStatus,
    OrderType,
    ReplayConfig,
)
from bmxbt.execution.model import fill_market_order

_ACTIVE_STATUSES = {OrderStatus.OPEN, OrderStatus.PARTIAL}


@dataclass
class ExecutionReport:
    fills: List[Fill]
    updated_orders: List[Order]


class ExecutionEngine:
    def __init__(self, config: ReplayConfig, market: MarketState):
        self.config = config
        self.market = market
        self.orders: Dict[str, Order] = {}
        self.pending_orders: List[Order] = []
        self.pending_cancels: Dict[str, int] = {}
        self.pending_replaces: List[Tuple[int, str, Optional[float], Optional[float]]] = []
        self._live: Dict[str, Order] = {}  # orders at the exchange that may still fill
        self._resting: set[str] = set()  # limit orders that have met the book once
        self._order_counter = 0
        self._rng = random.Random(config.seed)

    def _next_order_id(self) -> str:
        self._order_counter += 1
        return f"RPL-{self._order_counter:08d}"

    def place_order(
        self, side: int, qty: float, order_type: OrderType, price: Optional[float], ts: int
    ) -> Order:
        order_id = self._next_order_id()
        arrival_ts = ts + max(self.config.latency_ms, 0)
        order = Order(
            order_id=order_id,
            side=side,
            qty=qty,
            order_type=order_type,
            price=price,
            status=OrderStatus.PENDING,
            placed_ts=ts,
            arrival_ts=arrival_ts,
            last_update_ts=ts,
        )
        self.orders[order_id] = order
        self.pending_orders.append(order)
        return order

    def cancel_order(self, order_id: str, ts: int) -> bool:
        order = self.orders.get(order_id)
        if not order:
            return False
        if order.status in {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED}:
            return False
        cancel_latency = max(int(getattr(self.config, "cancel_latency_ms", 0)), 0)
        if cancel_latency <= 0:
            order.status = OrderStatus.CANCELLED
            order.last_update_ts = ts
            return True
        # Latency-symmetric with placement: the cancel only takes effect after the
        # exchange round-trip, so the resting order can still fill until then.
        self.pending_cancels.setdefault(order_id, ts + cancel_latency)
        return True

    def _apply_pending_cancels(self, ts: int) -> None:
        if not self.pending_cancels:
            return
        still_pending: Dict[str, int] = {}
        for order_id, effective_ts in self.pending_cancels.items():
            if effective_ts > ts:
                still_pending[order_id] = effective_ts
                continue
            order = self.orders.get(order_id)
            # An order that has not arrived yet is cancelled too, or it would come alive later.
            if order and order.status in _ACTIVE_STATUSES | {OrderStatus.PENDING}:
                order.status = OrderStatus.CANCELLED
                order.last_update_ts = effective_ts
        self.pending_cancels = still_pending

    def replace_order(
        self, order_id: str, qty: Optional[float], price: Optional[float], ts: int
    ) -> Optional[Order]:
        order = self.orders.get(order_id)
        if not order:
            return None
        if order.status in {OrderStatus.FILLED, OrderStatus.CANCELLED, OrderStatus.REJECTED}:
            return None
        latency = max(self.config.latency_ms, 0)
        if latency > 0:
            # Like a new order, a change reaches the exchange after the latency; until then the
            # old price and size are in force.
            self.pending_replaces.append((ts + latency, order_id, qty, price))
        else:
            self._replace(order, qty, price, ts)
        return order

    def _replace(
        self, order: Order, qty: Optional[float], price: Optional[float], ts: int
    ) -> None:
        if qty is not None:
            order.qty = qty
        if price is not None:
            order.price = price
        order.last_update_ts = ts
        order.queue_qty = self._estimate_queue(order)
        order.cum_volume = 0.0
        self._resting.discard(order.order_id)

    def _apply_pending_replaces(self, ts: int) -> None:
        due = [change for change in self.pending_replaces if change[0] <= ts]
        if not due:
            return
        self.pending_replaces = [change for change in self.pending_replaces if change[0] > ts]
        for effective_ts, order_id, qty, price in due:
            order = self.orders[order_id]
            if order.status in _ACTIVE_STATUSES | {OrderStatus.PENDING}:
                self._replace(order, qty, price, effective_ts)

    def _activate_pending(self, ts: int) -> List[Order]:
        ready = [order for order in self.pending_orders if order.arrival_ts <= ts]
        if not ready:
            return []
        self.pending_orders = [
            order for order in self.pending_orders if order.arrival_ts > ts
        ]
        for order in ready:
            if order.status == OrderStatus.PENDING:
                order.status = OrderStatus.OPEN
                order.queue_qty = self._estimate_queue(order)
                self._live[order.order_id] = order
        return ready

    def _open_orders(self, order_type: OrderType) -> List[Order]:
        over = [key for key, o in self._live.items() if o.status not in _ACTIVE_STATUSES]
        for key in over:
            del self._live[key]
            self._resting.discard(key)
        return [order for order in self._live.values() if order.order_type == order_type]

    def _estimate_queue(self, order: Order) -> float:
        if order.price is None:
            return 0.0
        if order.side > 0:
            for level in self.market.book.bids:
                if level.price == order.price:
                    return level.qty
        else:
            for level in self.market.book.asks:
                if level.price == order.price:
                    return level.qty
        return 0.0

    def _fee_bps(self, liquidity: str) -> float:
        if liquidity == "maker" and self.config.maker_fee_bps is not None:
            return self.config.maker_fee_bps
        if liquidity == "taker" and self.config.taker_fee_bps is not None:
            return self.config.taker_fee_bps
        return self.config.fees_bps

    def _compute_fee(self, price: float, qty: float, liquidity: str) -> float:
        return price * qty * self._fee_bps(liquidity) / 10_000.0

    def _participation_capped(self, qty: float, trade_qty: float) -> float:
        """Cap a resting-order fill to a fraction of the crossing trade's volume.

        A resting order cannot realistically take more than a share of the volume
        that trades at its price. Disabled (returns qty unchanged) when
        participation_cap <= 0.
        """
        cap = getattr(self.config, "participation_cap", 0.0)
        if cap and cap > 0:
            return min(qty, cap * trade_qty)
        return qty

    def _assert_causal(self, order: Order, ts: int) -> None:
        """A fill must never precede the order's arrival (= decision + latency),
        which is the no-lookahead contract (AUDIT.md Phase 4 #2 / Phase 5). Fail
        loud so any regression in activation/fill routing is caught immediately."""
        if ts < order.arrival_ts:
            raise ValueError(
                f"causality violation: fill ts {ts} precedes order {order.order_id} "
                f"arrival {order.arrival_ts} (decision {order.placed_ts})"
            )

    def _book_arrays(self) -> Tuple[List[float], List[float], List[float], List[float]]:
        bid_px = [level.price for level in self.market.book.bids]
        bid_qty = [level.qty for level in self.market.book.bids]
        ask_px = [level.price for level in self.market.book.asks]
        ask_qty = [level.qty for level in self.market.book.asks]
        return bid_px, bid_qty, ask_px, ask_qty

    def _apply_slippage(self, side: int, price: float) -> float:
        if self.config.slippage_bps <= 0:
            return price
        slip = self.config.slippage_bps / 10_000.0
        return price * (1 + slip if side > 0 else 1 - slip)

    @staticmethod
    def _average_in(order: Order, qty: float, price: float) -> None:
        paid = order.filled_qty * order.avg_fill_price + qty * price
        order.filled_qty += qty
        order.avg_fill_price = paid / order.filled_qty

    @staticmethod
    def _worse(side: int, price: float, trade_price: Optional[float]) -> float:
        """The book may be older than the trade that woke the order up: take the worse of both."""
        if trade_price is None or trade_price <= 0:
            return price
        return max(price, trade_price) if side > 0 else min(price, trade_price)

    def _settle_market_fill(
        self, order: Order, filled_qty: float, fill_px: float, ts: int
    ) -> List[Fill]:
        if filled_qty <= 0:
            return []
        self._assert_causal(order, ts)
        self._average_in(order, filled_qty, fill_px)
        order.last_update_ts = ts
        order.status = (
            OrderStatus.FILLED if order.remaining <= 1e-12 else OrderStatus.PARTIAL
        )
        fee = self._compute_fee(fill_px, filled_qty, "taker")
        return [
            Fill(
                order_id=order.order_id,
                ts=ts,
                side=order.side,
                qty=filled_qty,
                price=fill_px,
                fee=fee,
                liquidity="taker",
            )
        ]

    def _handle_empty_book(self, order: Order, ts: int) -> List[Fill]:
        policy = getattr(self.config, "on_empty_book", "reject")
        if policy == "last_price":
            last = self.market.last_price
            if last > 0:
                fill_px = self._apply_slippage(order.side, last)
                return self._settle_market_fill(order, order.remaining, fill_px, ts)
            return []
        order.status = OrderStatus.REJECTED
        order.last_update_ts = ts
        return []

    def _fill_market_order(
        self, order: Order, ts: int, trade_price: Optional[float] = None
    ) -> List[Fill]:
        if order.remaining <= 0:
            return []
        side = order.side
        fill_px = 0.0
        filled_qty = 0.0
        if self.config.market_fill == MarketFillModel.MID:
            px = self.market.mid or 0.0
            if px > 0:
                fill_px, filled_qty = px, order.remaining
        elif self.config.market_fill == MarketFillModel.TOP:
            top = self.market.best_ask if side > 0 else self.market.best_bid
            px = top or 0.0
            if px > 0:
                fill_px, filled_qty = px, order.remaining
        else:
            bid_px, bid_qty, ask_px, ask_qty = self._book_arrays()
            fill_px, filled_qty, _ = fill_market_order(
                bid_px,
                bid_qty,
                ask_px,
                ask_qty,
                side,
                order.remaining,
                use_rust=True,
            )
        if filled_qty <= 0 or fill_px <= 0:
            return self._handle_empty_book(order, ts)
        fill_px = self._apply_slippage(side, self._worse(side, fill_px, trade_price))
        return self._settle_market_fill(order, filled_qty, fill_px, ts)

    def _process_market_orders(self, ts: int) -> List[Fill]:
        fills: List[Fill] = []
        for order in self._open_orders(OrderType.MARKET):
            if order.remaining > 0:
                fills.extend(self._fill_market_order(order, ts))
        return fills

    def _take_marketable_limit(
        self, order: Order, ts: int, trade_price: Optional[float] = None
    ) -> List[Fill]:
        """A limit order that crosses the book it meets first takes liquidity, never worse than its
        price. One that rests and is crossed later is filled at its own price, not at a better one."""
        if order.order_type != OrderType.LIMIT or order.price is None or order.remaining <= 0:
            return []
        rests = order.order_id in self._resting
        self._resting.add(order.order_id)
        if trade_price is not None and (trade_price - order.price) * order.side > 0:
            return []  # the market has moved away since that book: the order rests
        if order.side > 0:
            levels = self.market.book.asks

            def crosses(px: float) -> bool:
                return px <= order.price
        else:
            levels = self.market.book.bids

            def crosses(px: float) -> bool:
                return px >= order.price
        if not levels or not crosses(levels[0].price):
            return []
        remaining = order.remaining
        notional = 0.0
        filled = 0.0
        for level in levels:
            if remaining <= 0 or not crosses(level.price):
                break
            take = min(remaining, level.qty)
            if take <= 0:
                continue
            notional += take * level.price
            filled += take
            remaining -= take
        if filled <= 0:
            return []
        if rests:
            return self._apply_limit_fill(order, filled, ts)
        vwap = self._apply_slippage(
            order.side, self._worse(order.side, notional / filled, trade_price)
        )
        vwap = min(vwap, order.price) if order.side > 0 else max(vwap, order.price)
        return self._settle_market_fill(order, filled, vwap, ts)

    def _process_marketable_limits(self, ts: int) -> List[Fill]:
        fills: List[Fill] = []
        for order in self._open_orders(OrderType.LIMIT):
            fills.extend(self._take_marketable_limit(order, ts))
        return fills

    def _trade_crosses(self, order: Order, trade_price: float, trade_side: int) -> bool:
        if order.price is None:
            return False
        if order.side > 0:
            return trade_price <= order.price and trade_side < 0
        return trade_price >= order.price and trade_side > 0

    def _fill_limit_order(
        self, order: Order, trade_price: float, trade_qty: float, trade_side: int, ts: int
    ) -> List[Fill]:
        if order.price is None or order.remaining <= 0:
            return []
        if not self._trade_crosses(order, trade_price, trade_side):
            return []

        order.cum_volume += trade_qty
        model = self.config.fill_model
        queue_target = self.config.queue_alpha * order.queue_qty + order.remaining

        if model == FillModel.OPTIMISTIC:
            fill_qty = self._participation_capped(min(order.remaining, trade_qty), trade_qty)
            return self._apply_limit_fill(order, fill_qty, ts)

        if model == FillModel.CONSERVATIVE:
            if order.cum_volume < queue_target:
                return []
            fill_qty = self._participation_capped(order.remaining, trade_qty)
            return self._apply_limit_fill(order, fill_qty, ts)

        if model == FillModel.PROBABILISTIC:
            denom = max(queue_target, 1e-9)
            ratio = min(order.cum_volume / denom, 1.0)
            if not self.config.deterministic and self._rng.random() > ratio:
                return []
            fill_qty = self._participation_capped(min(order.remaining, trade_qty * ratio), trade_qty)
            if fill_qty <= 0:
                return []
            return self._apply_limit_fill(order, fill_qty, ts)

        return []

    def _apply_limit_fill(self, order: Order, qty: float, ts: int) -> List[Fill]:
        if qty <= 0:
            return []
        self._assert_causal(order, ts)
        self._average_in(order, qty, order.price or 0.0)
        order.last_update_ts = ts
        if order.filled_qty >= order.qty:
            order.status = OrderStatus.FILLED
        else:
            order.status = OrderStatus.PARTIAL
        liquidity = "maker"
        fee = self._compute_fee(order.price or 0.0, qty, liquidity)
        return [
            Fill(
                order_id=order.order_id,
                ts=ts,
                side=order.side,
                qty=qty,
                price=order.price or 0.0,
                fee=fee,
                liquidity=liquidity,
            )
        ]

    def on_snapshot(self, ts: int) -> ExecutionReport:
        self._apply_pending_cancels(ts)
        self._apply_pending_replaces(ts)
        activated = self._activate_pending(ts)
        fills: List[Fill] = []
        fills.extend(self._process_marketable_limits(ts))
        fills.extend(self._process_market_orders(ts))
        return ExecutionReport(fills=fills, updated_orders=activated)

    def on_trade(self, trade_price: float, trade_qty: float, trade_side: int, ts: int) -> ExecutionReport:
        self._apply_pending_cancels(ts)
        self._apply_pending_replaces(ts)
        activated = self._activate_pending(ts)
        fills: List[Fill] = []
        for order in activated:
            if order.status not in _ACTIVE_STATUSES:
                continue  # cancelled before it arrived
            if order.order_type == OrderType.MARKET and order.remaining > 0:
                fills.extend(self._fill_market_order(order, ts, trade_price))
        for order in activated:
            if order.status in _ACTIVE_STATUSES and order.order_type == OrderType.LIMIT:
                fills.extend(self._take_marketable_limit(order, ts, trade_price))
        for order in self._open_orders(OrderType.LIMIT):
            fills.extend(self._fill_limit_order(order, trade_price, trade_qty, trade_side, ts))
        return ExecutionReport(fills=fills, updated_orders=activated)

    def active_orders(self) -> Iterable[Order]:
        return [order for order in self.orders.values() if order.status in _ACTIVE_STATUSES]

    def cancel_all_orders(self, ts: int) -> int:
        cancelled = 0
        for order in self.orders.values():
            if order.status in {OrderStatus.PENDING, OrderStatus.OPEN, OrderStatus.PARTIAL}:
                order.status = OrderStatus.CANCELLED
                order.last_update_ts = ts
                cancelled += 1
        self.pending_orders = [o for o in self.pending_orders if o.status == OrderStatus.PENDING]
        return cancelled
