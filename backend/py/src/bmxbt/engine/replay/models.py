from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class EventType(str, Enum):
    TRADE = "trade"
    SNAPSHOT = "snapshot"
    BAR = "bar"
    FUNDING = "funding"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(str, Enum):
    PENDING = "pending"
    OPEN = "open"
    PARTIAL = "partial"
    FILLED = "filled"
    CANCELLED = "cancelled"
    REJECTED = "rejected"


class FillModel(str, Enum):
    OPTIMISTIC = "optimistic"
    CONSERVATIVE = "conservative"
    PROBABILISTIC = "probabilistic"


class MarketFillModel(str, Enum):
    MID = "mid"
    TOP = "top"
    DEPTH = "depth"


@dataclass(frozen=True)
class TradeEvent:
    ts: int
    price: float
    qty: float
    side: int
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SnapshotEvent:
    ts: int
    bids: List[tuple[float, float]]
    asks: List[tuple[float, float]]


@dataclass(frozen=True)
class FundingEvent:
    """Perpetual funding settlement. ``rate`` is the funding rate for the interval
    (e.g. 0.0001 = 1 bp); longs pay shorts when the rate is positive."""

    ts: int
    rate: float


@dataclass
class Order:
    order_id: str
    side: int
    qty: float
    order_type: OrderType
    price: Optional[float] = None
    status: OrderStatus = OrderStatus.PENDING
    placed_ts: int = 0
    arrival_ts: int = 0
    filled_qty: float = 0.0
    avg_fill_price: float = 0.0
    queue_qty: float = 0.0
    cum_volume: float = 0.0
    last_update_ts: int = 0

    @property
    def remaining(self) -> float:
        return max(self.qty - self.filled_qty, 0.0)


@dataclass(frozen=True)
class Fill:
    order_id: str
    ts: int
    side: int
    qty: float
    price: float
    fee: float
    liquidity: str


@dataclass(frozen=True)
class ReplayConfig:
    symbol: str
    start_ts: int
    end_ts: int
    depth_levels: int = 20
    fees_bps: float = 2.0
    maker_fee_bps: Optional[float] = None
    taker_fee_bps: Optional[float] = None
    fill_model: FillModel = FillModel.CONSERVATIVE
    queue_alpha: float = 0.6
    latency_ms: int = 0
    cancel_latency_ms: int = 0
    seed: int = 42
    deterministic: bool = True
    market_fill: MarketFillModel = MarketFillModel.DEPTH
    slippage_bps: float = 0.0
    on_empty_book: str = "reject"
    participation_cap: float = 0.0
    maintenance_margin_rate: float = 0.0
    liquidation_penalty_bps: float = 0.0
    bar_interval_ms: Optional[int] = None
    max_equity_points: int = 2000
    progress_interval_ms: int = 200
    max_leverage: float = 1.0
    position_mode: str = "net"
    risk_enabled: bool = False
    risk_limits: Dict[str, Any] = field(default_factory=dict)
