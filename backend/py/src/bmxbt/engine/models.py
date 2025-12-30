from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Bar:
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class Order:
    ts: int
    side: int
    qty: float


@dataclass(frozen=True)
class Fill:
    ts: int
    side: int
    qty: float
    price: float
    fee: float
    levels_used: int = 0


@dataclass(frozen=True)
class Trade:
    entry_ts: int
    exit_ts: int
    side: str
    qty: float
    entry_price: float
    exit_price: float
    pnl: float
    fees: float = 0.0
    reason: str = "strategy"


@dataclass(frozen=True)
class Position:
    ts: int
    qty: float
    avg_price: float
    unrealized_pnl: float
