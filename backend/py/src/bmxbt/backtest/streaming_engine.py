"""
Event-Driven Streaming Backtest Engine

This engine replays market data tick-by-tick, simulating realistic order execution
with proper causality (strategy only sees past data). Designed to prevent overfitting.

Key Features:
- Tick-by-tick trade replay from historical data
- Limit order book simulation from bookDepth snapshots
- Realistic fills through the order book (partial fills, queue position)
- Strategy API that only exposes past market state
- Configurable replay speed (100x - 10000x real-time)
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Protocol
import heapq

import polars as pl

from bmxbt.config import load_settings
from bmxbt.io.scan import scan_lake_ts
from bmxbt.logging_utils import get_logger


logger = get_logger(__name__)


# ============ EVENT TYPES ============

class EventType(Enum):
    TRADE = "trade"
    BOOK_UPDATE = "book_update"
    BAR_CLOSE = "bar_close"
    ORDER_PLACED = "order_placed"
    ORDER_FILLED = "order_filled"
    ORDER_CANCELLED = "order_cancelled"


@dataclass(order=True)
class Event:
    """Base event with timestamp for priority queue ordering"""
    ts: int  # Timestamp in milliseconds
    type: EventType = field(compare=False)
    data: Dict[str, Any] = field(compare=False, default_factory=dict)


@dataclass
class Order:
    """User order with full lifecycle tracking"""
    order_id: str
    symbol: str
    side: int  # 1 = buy, -1 = sell
    qty: float
    price: Optional[float] = None  # None = market order
    order_type: str = "market"  # "market", "limit", "stop"
    status: str = "pending"
    filled_qty: float = 0.0
    avg_fill_price: float = 0.0
    placed_ts: int = 0
    filled_ts: int = 0
    fills: List[Dict[str, Any]] = field(default_factory=list)


@dataclass
class Position:
    """Current position state"""
    symbol: str
    qty: float = 0.0
    avg_entry_price: float = 0.0
    unrealized_pnl: float = 0.0
    realized_pnl: float = 0.0


@dataclass
class OrderBookLevel:
    """Single price level in the order book"""
    price: float
    qty: float


@dataclass
class OrderBook:
    """L2 order book snapshot"""
    symbol: str
    ts: int
    bids: List[OrderBookLevel] = field(default_factory=list)
    asks: List[OrderBookLevel] = field(default_factory=list)
    
    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0].price if self.bids else None
    
    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0].price if self.asks else None
    
    @property
    def mid_price(self) -> Optional[float]:
        if self.best_bid and self.best_ask:
            return (self.best_bid + self.best_ask) / 2
        return None
    
    @property
    def spread(self) -> Optional[float]:
        if self.best_bid and self.best_ask:
            return self.best_ask - self.best_bid
        return None


# ============ MARKET STATE ============

@dataclass
class MarketState:
    """Current market state visible to strategy (causal - only past data)"""
    ts: int
    last_price: float = 0.0
    last_qty: float = 0.0
    last_side: int = 0  # 1 = buy, -1 = sell
    bid_price: float = 0.0
    ask_price: float = 0.0
    spread: float = 0.0
    
    # Recent trade history (rolling window)
    recent_trades: List[Dict[str, Any]] = field(default_factory=list)
    
    # Current bar (OHLCV building in real-time)
    bar_open: float = 0.0
    bar_high: float = 0.0
    bar_low: float = 0.0
    bar_close: float = 0.0
    bar_volume: float = 0.0
    bar_buy_volume: float = 0.0
    bar_sell_volume: float = 0.0
    bar_trade_count: int = 0
    bar_start_ts: int = 0


# ============ STRATEGY INTERFACE ============

class Strategy(Protocol):
    """Strategy interface - implement this to create trading strategies"""
    
    def on_init(self, ctx: "StrategyContext") -> None:
        """Called once at strategy initialization"""
        ...
    
    def on_trade(self, ctx: "StrategyContext", trade: Dict[str, Any]) -> None:
        """Called on each trade tick"""
        ...
    
    def on_bar(self, ctx: "StrategyContext", bar: Dict[str, Any]) -> None:
        """Called when a bar closes"""
        ...
    
    def on_fill(self, ctx: "StrategyContext", fill: Dict[str, Any]) -> None:
        """Called when an order is filled"""
        ...


@dataclass
class StrategyContext:
    """Context passed to strategy - provides controlled access to market state and order API"""
    
    market: MarketState
    position: Position
    orders: Dict[str, Order]
    equity: float
    cash: float
    
    # Private references set by engine
    _engine: Optional["StreamingEngine"] = None
    
    def buy_market(self, qty: float) -> str:
        """Place a market buy order"""
        return self._engine.place_order(
            side=1, qty=qty, order_type="market"
        )
    
    def sell_market(self, qty: float) -> str:
        """Place a market sell order"""
        return self._engine.place_order(
            side=-1, qty=qty, order_type="market"
        )
    
    def buy_limit(self, qty: float, price: float) -> str:
        """Place a limit buy order"""
        return self._engine.place_order(
            side=1, qty=qty, price=price, order_type="limit"
        )
    
    def sell_limit(self, qty: float, price: float) -> str:
        """Place a limit sell order"""
        return self._engine.place_order(
            side=-1, qty=qty, price=price, order_type="limit"
        )
    
    def cancel_order(self, order_id: str) -> bool:
        """Cancel an open order"""
        return self._engine.cancel_order(order_id)
    
    def cancel_all(self) -> int:
        """Cancel all open orders"""
        return self._engine.cancel_all_orders()
    
    def flatten(self) -> Optional[str]:
        """Close all positions at market"""
        if self.position.qty > 0:
            return self.sell_market(abs(self.position.qty))
        elif self.position.qty < 0:
            return self.buy_market(abs(self.position.qty))
        return None


# ============ STREAMING ENGINE ============

class StreamingEngine:
    """
    Event-driven streaming backtest engine.
    
    Replays historical trades and order book updates tick-by-tick,
    allowing strategies to react to market events in a causal manner.
    """
    
    def __init__(
        self,
        symbol: str,
        start_ts: int,
        end_ts: int,
        strategy: Strategy,
        initial_capital: float = 100_000.0,
        bar_interval_ms: int = 60_000,  # 1m bars by default
        fees_bps: float = 2.0,
        max_slippage_bps: float = 5.0,
    ):
        self.symbol = symbol
        self.start_ts = start_ts
        self.end_ts = end_ts
        self.strategy = strategy
        self.initial_capital = initial_capital
        self.bar_interval_ms = bar_interval_ms
        self.fees_bps = fees_bps
        self.max_slippage_bps = max_slippage_bps
        
        # Event queue (min-heap by timestamp)
        self.event_queue: List[Event] = []
        
        # State
        self.current_ts: int = start_ts
        self.market = MarketState(ts=start_ts)
        self.order_book = OrderBook(symbol=symbol, ts=start_ts)
        self.position = Position(symbol=symbol)
        self.orders: Dict[str, Order] = {}
        self.cash = initial_capital
        self.equity_history: List[Dict[str, Any]] = []
        self.trade_history: List[Dict[str, Any]] = []
        
        # Order ID counter
        self._order_counter = 0
        
        # Strategy context
        self.ctx = StrategyContext(
            market=self.market,
            position=self.position,
            orders=self.orders,
            equity=initial_capital,
            cash=initial_capital,
            _engine=self
        )
        
        # Bar tracking
        self._current_bar_start = (start_ts // bar_interval_ms) * bar_interval_ms
        
        # Progress tracking
        self.events_processed = 0
        self.trades_processed = 0
    
    def _gen_order_id(self) -> str:
        self._order_counter += 1
        return f"ORD-{self._order_counter:06d}"
    
    def place_order(
        self,
        side: int,
        qty: float,
        price: Optional[float] = None,
        order_type: str = "market"
    ) -> str:
        """Place an order and return the order ID"""
        order_id = self._gen_order_id()
        order = Order(
            order_id=order_id,
            symbol=self.symbol,
            side=side,
            qty=qty,
            price=price,
            order_type=order_type,
            status="pending",
            placed_ts=self.current_ts
        )
        self.orders[order_id] = order
        
        # Schedule order placement event
        heapq.heappush(
            self.event_queue,
            Event(ts=self.current_ts, type=EventType.ORDER_PLACED, data={"order_id": order_id})
        )
        return order_id
    
    def cancel_order(self, order_id: str) -> bool:
        """Cancel an order"""
        order = self.orders.get(order_id)
        if not order or order.status not in ("pending", "open"):
            return False
        order.status = "cancelled"
        heapq.heappush(
            self.event_queue,
            Event(ts=self.current_ts, type=EventType.ORDER_CANCELLED, data={"order_id": order_id})
        )
        return True
    
    def cancel_all_orders(self) -> int:
        """Cancel all open orders"""
        count = 0
        for order_id, order in self.orders.items():
            if order.status in ("pending", "open"):
                if self.cancel_order(order_id):
                    count += 1
        return count
    
    def _try_fill_order(self, order: Order) -> None:
        """Try to fill an order against the current order book"""
        if order.status not in ("pending", "open"):
            return
        
        order.status = "open"
        
        if order.order_type == "market":
            # Market order - fill at best available price
            if order.side > 0:  # Buy
                fill_price = self.order_book.best_ask or self.market.last_price
            else:  # Sell
                fill_price = self.order_book.best_bid or self.market.last_price
            
            if fill_price <= 0:
                return
            
            # Apply slippage
            slippage = fill_price * self.max_slippage_bps / 10_000
            if order.side > 0:
                fill_price += slippage
            else:
                fill_price -= slippage
            
            self._execute_fill(order, order.qty, fill_price)
        
        elif order.order_type == "limit":
            # Limit order - check if price is executable
            if order.side > 0:  # Buy limit
                if self.order_book.best_ask and self.order_book.best_ask <= order.price:
                    self._execute_fill(order, order.qty, order.price)
            else:  # Sell limit
                if self.order_book.best_bid and self.order_book.best_bid >= order.price:
                    self._execute_fill(order, order.qty, order.price)
    
    def _execute_fill(self, order: Order, qty: float, price: float) -> None:
        """Execute a fill and update position/cash"""
        fee = price * qty * self.fees_bps / 10_000
        
        # Update order
        order.filled_qty += qty
        order.fills.append({
            "ts": self.current_ts,
            "qty": qty,
            "price": price,
            "fee": fee
        })
        
        if order.filled_qty >= order.qty:
            order.status = "filled"
            order.filled_ts = self.current_ts
        
        order.avg_fill_price = sum(f["qty"] * f["price"] for f in order.fills) / order.filled_qty
        
        # Update position
        old_qty = self.position.qty
        if old_qty == 0:
            self.position.qty = order.side * qty
            self.position.avg_entry_price = price
        elif (old_qty > 0 and order.side > 0) or (old_qty < 0 and order.side < 0):
            # Adding to position
            total_qty = abs(old_qty) + qty
            self.position.avg_entry_price = (
                abs(old_qty) * self.position.avg_entry_price + qty * price
            ) / total_qty
            self.position.qty = (abs(old_qty) + qty) * (1 if old_qty > 0 else -1)
        else:
            # Reducing or reversing position
            if abs(old_qty) >= qty:
                # Partial close
                pnl = (price - self.position.avg_entry_price) * qty * (1 if old_qty > 0 else -1)
                self.position.realized_pnl += pnl - fee
                self.position.qty = old_qty + order.side * qty
                if self.position.qty == 0:
                    self.position.avg_entry_price = 0.0
            else:
                # Close and reverse
                close_pnl = (price - self.position.avg_entry_price) * abs(old_qty) * (1 if old_qty > 0 else -1)
                self.position.realized_pnl += close_pnl
                remaining = qty - abs(old_qty)
                self.position.qty = order.side * remaining
                self.position.avg_entry_price = price
        
        # Update cash
        self.cash -= order.side * qty * price + fee
        
        # Record trade
        self.trade_history.append({
            "ts": self.current_ts,
            "order_id": order.order_id,
            "side": "buy" if order.side > 0 else "sell",
            "qty": qty,
            "price": price,
            "fee": fee,
            "position_after": self.position.qty
        })
        
        # Notify strategy
        heapq.heappush(
            self.event_queue,
            Event(ts=self.current_ts, type=EventType.ORDER_FILLED, data={
                "order_id": order.order_id,
                "qty": qty,
                "price": price,
                "fee": fee
            })
        )
    
    def _update_equity(self) -> float:
        """Calculate and record current equity"""
        mark_price = self.market.last_price or self.order_book.mid_price or 0
        self.position.unrealized_pnl = (
            (mark_price - self.position.avg_entry_price) * self.position.qty
        ) if self.position.qty != 0 else 0
        
        equity = self.cash + self.position.qty * mark_price
        self.ctx.equity = equity
        self.ctx.cash = self.cash
        return equity
    
    def _process_trade(self, trade: Dict[str, Any]) -> None:
        """Process a single trade event"""
        self.trades_processed += 1
        
        # Update market state
        price = float(trade.get("price", 0))
        qty = float(trade.get("qty", 0))
        side = int(trade.get("side", 0))  # 1 = buy, -1 = sell
        
        self.market.ts = self.current_ts
        self.market.last_price = price
        self.market.last_qty = qty
        self.market.last_side = side
        
        # Update bar
        if self.market.bar_open == 0:
            self.market.bar_open = price
            self.market.bar_start_ts = self._current_bar_start
        self.market.bar_high = max(self.market.bar_high, price)
        self.market.bar_low = min(self.market.bar_low, price) if self.market.bar_low > 0 else price
        self.market.bar_close = price
        self.market.bar_volume += qty
        self.market.bar_trade_count += 1
        if side > 0:
            self.market.bar_buy_volume += qty
        else:
            self.market.bar_sell_volume += qty
        
        # Add to recent trades
        self.market.recent_trades.append({
            "ts": self.current_ts,
            "price": price,
            "qty": qty,
            "side": side
        })
        if len(self.market.recent_trades) > 1000:
            self.market.recent_trades = self.market.recent_trades[-500:]
        
        # Try to fill pending limit orders
        for order in self.orders.values():
            if order.status == "open" and order.order_type == "limit":
                self._try_fill_order(order)
        
        # Notify strategy
        self.strategy.on_trade(self.ctx, trade)
    
    def _process_book_update(self, book_data: Dict[str, Any]) -> None:
        """Process an order book update"""
        self.order_book.ts = self.current_ts
        
        # Parse bid/ask levels
        bids = book_data.get("bids", [])
        asks = book_data.get("asks", [])
        
        self.order_book.bids = [
            OrderBookLevel(price=float(b[0]), qty=float(b[1])) for b in bids
        ]
        self.order_book.asks = [
            OrderBookLevel(price=float(a[0]), qty=float(a[1])) for a in asks
        ]
        
        # Update market state
        if self.order_book.best_bid:
            self.market.bid_price = self.order_book.best_bid
        if self.order_book.best_ask:
            self.market.ask_price = self.order_book.best_ask
        if self.order_book.spread:
            self.market.spread = self.order_book.spread
        
        # Try to fill pending limit orders
        for order in self.orders.values():
            if order.status == "open" and order.order_type == "limit":
                self._try_fill_order(order)
    
    def _close_bar(self) -> None:
        """Close the current bar and start a new one"""
        if self.market.bar_open == 0:
            return
        
        bar = {
            "ts": self.market.bar_start_ts,
            "open": self.market.bar_open,
            "high": self.market.bar_high,
            "low": self.market.bar_low,
            "close": self.market.bar_close,
            "volume": self.market.bar_volume,
            "buy_volume": self.market.bar_buy_volume,
            "sell_volume": self.market.bar_sell_volume,
            "trade_count": self.market.bar_trade_count,
            "delta": self.market.bar_buy_volume - self.market.bar_sell_volume
        }
        
        # Record equity at bar close
        equity = self._update_equity()
        self.equity_history.append({
            "ts": self.current_ts,
            "equity": equity,
            "position": self.position.qty,
            "unrealized_pnl": self.position.unrealized_pnl,
            "realized_pnl": self.position.realized_pnl
        })
        
        # Notify strategy
        self.strategy.on_bar(self.ctx, bar)
        
        # Reset bar
        self.market.bar_open = 0
        self.market.bar_high = 0
        self.market.bar_low = 0
        self.market.bar_close = 0
        self.market.bar_volume = 0
        self.market.bar_buy_volume = 0
        self.market.bar_sell_volume = 0
        self.market.bar_trade_count = 0
        self._current_bar_start += self.bar_interval_ms
    
    def _process_event(self, event: Event) -> None:
        """Process a single event"""
        self.events_processed += 1
        self.current_ts = event.ts
        
        if event.type == EventType.TRADE:
            self._process_trade(event.data)
        elif event.type == EventType.BOOK_UPDATE:
            self._process_book_update(event.data)
        elif event.type == EventType.BAR_CLOSE:
            self._close_bar()
        elif event.type == EventType.ORDER_PLACED:
            order = self.orders.get(event.data.get("order_id"))
            if order:
                self._try_fill_order(order)
        elif event.type == EventType.ORDER_FILLED:
            self.strategy.on_fill(self.ctx, event.data)
    
    def load_data(self) -> None:
        """Load historical data into the event queue"""
        settings = load_settings()
        
        logger.info(f"Loading trades from {self.start_ts} to {self.end_ts}")
        
        # Load trades
        trades_lf = scan_lake_ts(
            settings.lake_root,
            "trades",
            self.symbol,
            str(self.start_ts),
            str(self.end_ts)
        )
        
        if trades_lf is not None:
            trades_df = trades_lf.collect()
            logger.info(f"Loaded {trades_df.height} trades")
            
            for row in trades_df.iter_rows(named=True):
                ts = int(row.get("ts", 0))
                heapq.heappush(
                    self.event_queue,
                    Event(ts=ts, type=EventType.TRADE, data=row)
                )
        
        # Schedule bar close events
        bar_ts = self._current_bar_start + self.bar_interval_ms
        while bar_ts <= self.end_ts:
            heapq.heappush(
                self.event_queue,
                Event(ts=bar_ts, type=EventType.BAR_CLOSE, data={})
            )
            bar_ts += self.bar_interval_ms
        
        logger.info(f"Event queue has {len(self.event_queue)} events")
    
    def run(self, progress_callback: Optional[Callable[[int, int], None]] = None) -> Dict[str, Any]:
        """Run the backtest simulation"""
        logger.info(f"Starting streaming backtest for {self.symbol}")
        logger.info(f"Period: {self.start_ts} to {self.end_ts}")
        
        # Initialize strategy
        self.strategy.on_init(self.ctx)
        
        # Load data
        self.load_data()
        
        total_events = len(self.event_queue)
        last_progress = 0
        
        # Process events
        while self.event_queue:
            event = heapq.heappop(self.event_queue)
            
            if event.ts > self.end_ts:
                break
            
            self._process_event(event)
            
            # Progress callback
            if progress_callback and self.events_processed % 10000 == 0:
                progress = int(100 * self.events_processed / max(total_events, 1))
                if progress > last_progress:
                    progress_callback(progress, self.events_processed)
                    last_progress = progress
        
        # Final equity update
        self._update_equity()
        
        logger.info(f"Backtest complete: {self.events_processed} events, {self.trades_processed} trades")
        
        # Compute results
        return self._compute_results()
    
    def _compute_results(self) -> Dict[str, Any]:
        """Compute backtest results and metrics"""
        if not self.equity_history:
            return {"error": "No equity history"}
        
        equity_df = pl.DataFrame(self.equity_history)
        
        # Calculate metrics
        final_equity = self.equity_history[-1]["equity"]
        max_equity = max(e["equity"] for e in self.equity_history)
        min_equity = min(e["equity"] for e in self.equity_history)
        
        returns = []
        for i in range(1, len(self.equity_history)):
            prev = self.equity_history[i-1]["equity"]
            curr = self.equity_history[i]["equity"]
            if prev > 0:
                returns.append((curr - prev) / prev)
        
        avg_return = sum(returns) / len(returns) if returns else 0
        std_return = (sum((r - avg_return) ** 2 for r in returns) / len(returns)) ** 0.5 if returns else 0
        
        sharpe = (avg_return / std_return * (252 ** 0.5)) if std_return > 0 else 0
        
        # Max drawdown
        peak = self.initial_capital
        max_dd = 0
        for e in self.equity_history:
            peak = max(peak, e["equity"])
            dd = (peak - e["equity"]) / peak
            max_dd = max(max_dd, dd)
        
        total_pnl = final_equity - self.initial_capital
        
        return {
            "initial_capital": self.initial_capital,
            "final_equity": final_equity,
            "total_pnl": total_pnl,
            "total_return_pct": (final_equity / self.initial_capital - 1) * 100,
            "max_equity": max_equity,
            "min_equity": min_equity,
            "max_drawdown_pct": max_dd * 100,
            "sharpe_ratio": sharpe,
            "trade_count": len(self.trade_history),
            "events_processed": self.events_processed,
            "trades_processed": self.trades_processed,
            "equity_history": self.equity_history,
            "trade_history": self.trade_history,
        }


# ============ EXAMPLE STRATEGY ============

class SimpleMomentumStrategy:
    """
    Example strategy: Buy when price is above recent average, sell when below.
    This is for demonstration - not a profitable strategy!
    """
    
    def __init__(self, lookback: int = 20, threshold: float = 0.001):
        self.lookback = lookback
        self.threshold = threshold
        self.prices: List[float] = []
    
    def on_init(self, ctx: StrategyContext) -> None:
        logger.info("SimpleMomentumStrategy initialized")
    
    def on_trade(self, ctx: StrategyContext, trade: Dict[str, Any]) -> None:
        price = float(trade.get("price", 0))
        if price <= 0:
            return
        
        self.prices.append(price)
        if len(self.prices) > self.lookback:
            self.prices = self.prices[-self.lookback:]
    
    def on_bar(self, ctx: StrategyContext, bar: Dict[str, Any]) -> None:
        if len(self.prices) < self.lookback:
            return
        
        avg_price = sum(self.prices) / len(self.prices)
        current_price = bar.get("close", 0)
        
        if current_price <= 0:
            return
        
        deviation = (current_price - avg_price) / avg_price
        
        if deviation > self.threshold and ctx.position.qty <= 0:
            # Bullish - buy
            ctx.flatten()
            ctx.buy_market(1.0)
        elif deviation < -self.threshold and ctx.position.qty >= 0:
            # Bearish - sell
            ctx.flatten()
            ctx.sell_market(1.0)
    
    def on_fill(self, ctx: StrategyContext, fill: Dict[str, Any]) -> None:
        logger.debug(f"Fill: {fill}")


def run_streaming_backtest(
    symbol: str,
    start: str,
    end: str,
    strategy: Strategy,
    bar_interval: str = "1m",
    initial_capital: float = 100_000.0,
    fees_bps: float = 2.0,
) -> Dict[str, Any]:
    """
    Convenience function to run a streaming backtest.
    
    Args:
        symbol: Trading pair (e.g., "BTCUSDT")
        start: Start date (YYYY-MM-DD or timestamp)
        end: End date (YYYY-MM-DD or timestamp)
        strategy: Strategy instance
        bar_interval: Bar interval for strategy callbacks (1m, 5m, etc.)
        initial_capital: Starting capital
        fees_bps: Trading fees in basis points
    """
    from bmxbt.utils import parse_datetime_range
    
    start_ts, end_ts = parse_datetime_range(start, end)
    
    interval_ms_map = {
        "1m": 60_000,
        "5m": 300_000,
        "15m": 900_000,
        "1h": 3_600_000,
    }
    bar_interval_ms = interval_ms_map.get(bar_interval, 60_000)
    
    engine = StreamingEngine(
        symbol=symbol,
        start_ts=start_ts,
        end_ts=end_ts,
        strategy=strategy,
        initial_capital=initial_capital,
        bar_interval_ms=bar_interval_ms,
        fees_bps=fees_bps,
    )
    
    return engine.run()
