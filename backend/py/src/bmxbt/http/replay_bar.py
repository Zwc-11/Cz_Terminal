from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional

from bmxbt.engine.replay.market_state import MarketState
from bmxbt.engine.replay.models import Fill
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.engine.replay.recorder import ReplayRecorder

from .runtime import cap_order_qty_for_bar


class BarOrdersAPI:
    def __init__(self) -> None:
        self._orders: List[Dict[str, Any]] = []
        self._cancel_all = False

    def cancel_all(self) -> None:
        """Withdraw every limit order that is still waiting."""
        self._cancel_all = True

    def take_cancel_all(self) -> bool:
        asked, self._cancel_all = self._cancel_all, False
        return asked

    def buy_market(self, qty: float) -> None:
        self._orders.append({"side": "buy", "qty": qty, "type": "market"})

    def sell_market(self, qty: float) -> None:
        self._orders.append({"side": "sell", "qty": qty, "type": "market"})

    def buy_limit(self, qty: float, price: float) -> None:
        self._orders.append({"side": "buy", "qty": qty, "type": "limit", "price": price})

    def sell_limit(self, qty: float, price: float) -> None:
        self._orders.append({"side": "sell", "qty": qty, "type": "limit", "price": price})

    def drain(self) -> List[Dict[str, Any]]:
        orders = self._orders
        self._orders = []
        return orders


def normalize_bar_orders(result: Any, orders_api: BarOrdersAPI) -> List[Dict[str, Any]]:
    orders: List[Dict[str, Any]] = []
    if isinstance(result, dict):
        orders.append(result)
    elif isinstance(result, list):
        orders.extend(item for item in result if isinstance(item, dict))
    orders.extend(orders_api.drain())
    return orders


@dataclass
class _Waiting:
    side: int
    qty: float
    limit: Optional[float]


def _read_orders(orders: List[Dict[str, Any]]) -> List[_Waiting]:
    out: List[_Waiting] = []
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
        is_limit = str(order.get("type", "market")).lower() == "limit"
        limit = float(order["price"]) if is_limit and order.get("price") is not None else None
        out.append(_Waiting(side, qty, limit))
    return out


def _fill_price(order: _Waiting, bar: Dict[str, Any]) -> Optional[float]:
    """What a bar that opens after the order was sent gives it; None when it does not fill.

    A market order gets the open. A limit order that is already through the open gets the open;
    otherwise the bar has to trade beyond its price, because a touch may go to others first.
    """
    opened = float(bar.get("open", bar.get("close", 0.0)))
    if order.limit is None:
        return opened
    if (opened - order.limit) * order.side <= 0:
        return opened
    beyond = float(bar["low"]) < order.limit if order.side > 0 else float(bar["high"]) > order.limit
    return order.limit if beyond else None


def _fill(
    order: _Waiting,
    price: float,
    *,
    ts: int,
    max_leverage: float,
    fees_bps: float,
    portfolio: PortfolioState,
    recorder: ReplayRecorder,
) -> None:
    qty = cap_order_qty_for_bar(max_leverage, order.side, order.qty, price, portfolio)
    if qty <= 0:
        return
    fee = price * qty * fees_bps / 10_000.0
    update = portfolio.apply_fill(
        Fill(
            order_id="bar", ts=ts, side=order.side, qty=qty, price=price, fee=fee, liquidity="taker"
        )
    )
    recorder.record_fill(
        ts,
        "BUY" if order.side > 0 else "SELL",
        qty,
        price,
        fee,
        update["pnl"],
        update["position"],
    )


def run_bar_strategy(
    *,
    strategy: Any,
    bars_rows: List[Dict[str, Any]],
    start_ms: int,
    fees_bps: float,
    max_leverage: float,
    max_equity_points: int,
    progress_cb: Callable[[int, int], None] | None = None,
) -> tuple[PortfolioState, ReplayRecorder]:
    """Show the strategy one closed bar at a time and trade its orders in the bars that follow.

    Until December 2026 an order was filled inside the bar that caused it: a market order at that
    bar's close, a limit order at once at its own price, even when nothing ever traded there.
    A limit order now waits until a bar trades beyond it or ``orders.cancel_all()`` is called.
    """
    portfolio = PortfolioState(cash=100_000.0)
    recorder = ReplayRecorder(max_equity_points=max_equity_points)
    market = MarketState(ts=start_ms)
    orders_api = BarOrdersAPI()
    bars_history: List[Dict[str, Any]] = []
    waiting: List[_Waiting] = []
    total = len(bars_rows)
    common = {
        "max_leverage": max_leverage,
        "fees_bps": fees_bps,
        "portfolio": portfolio,
        "recorder": recorder,
    }

    for idx, bar in enumerate(bars_rows, start=1):
        ts = int(bar.get("ts") or bar.get("bar_ts") or 0)
        close = float(bar.get("close", 0.0))
        still: List[_Waiting] = []
        for order in waiting:
            price = _fill_price(order, bar)
            if price is None:
                still.append(order)
            elif price > 0:
                _fill(order, price, ts=ts, **common)
        waiting = still
        market.ts = ts
        market.last_price = close
        bars_history.append(bar)
        result = strategy.handle_bar(bar, market, portfolio, orders_api, bars_history)
        if orders_api.take_cancel_all():
            waiting = []
        waiting.extend(_read_orders(normalize_bar_orders(result, orders_api)))
        equity = portfolio.mark(close)
        recorder.record_equity(ts, equity)
        recorder.record_position(
            ts,
            portfolio.position.qty,
            portfolio.position.avg_price,
            portfolio.position.unrealized_pnl,
        )
        if progress_cb is not None and (idx % 250 == 0 or idx == total):
            progress_cb(idx, total)

    if bars_rows and portfolio.position.qty != 0:
        # The data ends here. What is still open is closed at the last price, fee included; orders
        # still waiting are dropped, because no later bar can fill them.
        last_bar = bars_rows[-1]
        last_ts = int(last_bar.get("ts") or last_bar.get("bar_ts") or 0)
        last_close = float(last_bar.get("close", 0.0))
        side = -1 if portfolio.position.qty > 0 else 1
        _fill(
            _Waiting(side, abs(float(portfolio.position.qty)), None), last_close, ts=last_ts, **common
        )
        recorder.record_equity(last_ts, portfolio.mark(last_close))
        recorder.record_position(
            last_ts,
            portfolio.position.qty,
            portfolio.position.avg_price,
            portfolio.position.unrealized_pnl,
        )

    return portfolio, recorder
