from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class BookLevel:
    price: float
    qty: float


@dataclass
class OrderBook:
    bids: List[BookLevel] = field(default_factory=list)
    asks: List[BookLevel] = field(default_factory=list)

    @property
    def best_bid(self) -> Optional[float]:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Optional[float]:
        return self.asks[0].price if self.asks else None

    @property
    def spread(self) -> Optional[float]:
        if self.best_bid is None or self.best_ask is None:
            return None
        return self.best_ask - self.best_bid

    def bid_depth(self, levels: int | None = None) -> float:
        depth = self.bids if levels is None else self.bids[:levels]
        return sum(level.qty for level in depth)

    def ask_depth(self, levels: int | None = None) -> float:
        depth = self.asks if levels is None else self.asks[:levels]
        return sum(level.qty for level in depth)


@dataclass
class MarketState:
    ts: int = 0
    last_price: float = 0.0
    last_qty: float = 0.0
    last_side: int = 0
    book: OrderBook = field(default_factory=OrderBook)

    def update_trade(self, ts: int, price: float, qty: float, side: int) -> None:
        self.ts = ts
        self.last_price = price
        self.last_qty = qty
        self.last_side = side

    def update_snapshot(self, ts: int, bids: List[BookLevel], asks: List[BookLevel]) -> None:
        self.ts = ts
        self.book = OrderBook(bids=bids, asks=asks)

    @property
    def best_bid(self) -> Optional[float]:
        return self.book.best_bid

    @property
    def best_ask(self) -> Optional[float]:
        return self.book.best_ask

    @property
    def mid(self) -> Optional[float]:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2.0

    @property
    def spread(self) -> Optional[float]:
        return self.book.spread

    @property
    def imbalance(self) -> Optional[float]:
        bid_depth = self.book.bid_depth(1)
        ask_depth = self.book.ask_depth(1)
        total = bid_depth + ask_depth
        if total <= 0:
            return None
        return (bid_depth - ask_depth) / total

    @property
    def microprice(self) -> Optional[float]:
        if self.best_bid is None or self.best_ask is None:
            return None
        bid_qty = self.book.bid_depth(1)
        ask_qty = self.book.ask_depth(1)
        total = bid_qty + ask_qty
        if total <= 0:
            return None
        return (self.best_ask * bid_qty + self.best_bid * ask_qty) / total
