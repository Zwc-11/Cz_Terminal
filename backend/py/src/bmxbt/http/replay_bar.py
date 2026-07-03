from __future__ import annotations

from typing import Any, Callable, Dict, List

from bmxbt.engine.replay.market_state import MarketState
from bmxbt.engine.replay.models import Fill
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.engine.replay.recorder import ReplayRecorder

from .runtime import cap_order_qty_for_bar


class BarOrdersAPI:
    def __init__(self) -> None:
        self._orders: List[Dict[str, Any]] = []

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


def apply_bar_orders(
    orders: List[Dict[str, Any]],
    *,
    ts: int,
    price: float,
    max_leverage: float,
    fees_bps: float,
    portfolio: PortfolioState,
    recorder: ReplayRecorder,
) -> None:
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
        fill_price = price
        if order_type == "limit" and order.get("price") is not None:
            fill_price = float(order.get("price"))
        qty = cap_order_qty_for_bar(max_leverage, side, qty, fill_price, portfolio)
        if qty <= 0:
            continue
        fee = fill_price * qty * fees_bps / 10_000.0
        fill = Fill(
            order_id="bar",
            ts=ts,
            side=side,
            qty=qty,
            price=fill_price,
            fee=fee,
            liquidity="taker",
        )
        update = portfolio.apply_fill(fill)
        recorder.record_fill(
            ts,
            "BUY" if side > 0 else "SELL",
            qty,
            fill_price,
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
    portfolio = PortfolioState(cash=100_000.0)
    recorder = ReplayRecorder(max_equity_points=max_equity_points)
    market = MarketState(ts=start_ms)
    orders_api = BarOrdersAPI()
    bars_history: List[Dict[str, Any]] = []
    total = len(bars_rows)

    for idx, bar in enumerate(bars_rows, start=1):
        ts = int(bar.get("ts") or bar.get("bar_ts") or 0)
        close = float(bar.get("close", 0.0))
        market.ts = ts
        market.last_price = close
        bars_history.append(bar)
        result = strategy.handle_bar(bar, market, portfolio, orders_api, bars_history)
        orders = normalize_bar_orders(result, orders_api)
        if orders:
            apply_bar_orders(
                orders,
                ts=ts,
                price=close,
                max_leverage=max_leverage,
                fees_bps=fees_bps,
                portfolio=portfolio,
                recorder=recorder,
            )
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

    if bars_rows:
        last_bar = bars_rows[-1]
        last_ts = int(last_bar.get("ts") or last_bar.get("bar_ts") or 0)
        last_close = float(last_bar.get("close", 0.0))
        if portfolio.position.qty != 0:
            exit_side = "sell" if portfolio.position.qty > 0 else "buy"
            exit_qty = abs(float(portfolio.position.qty))
            apply_bar_orders(
                [{"side": exit_side, "qty": exit_qty, "type": "market"}],
                ts=last_ts,
                price=last_close,
                max_leverage=max_leverage,
                fees_bps=fees_bps,
                portfolio=portfolio,
                recorder=recorder,
            )
            equity = portfolio.mark(last_close)
            recorder.record_equity(last_ts, equity)
            recorder.record_position(
                last_ts,
                portfolio.position.qty,
                portfolio.position.avg_price,
                portfolio.position.unrealized_pnl,
            )

    return portfolio, recorder
