from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class RiskMode(str, Enum):
    NORMAL = "normal"
    REDUCE_ONLY = "reduce_only"
    CANCEL_ONLY = "cancel_only"
    HALTED = "halted"


@dataclass(frozen=True)
class RiskLimits:
    max_order_qty: float = 5.0
    max_abs_position_qty: float = 25.0
    max_notional_per_order: float = 500_000.0
    max_leverage: float = 5.0
    max_orders_per_min: int = 120
    min_order_interval_ms: int = 0
    max_limit_deviation_bps: float = 30.0
    reduce_only_drawdown_pct: float = 0.18
    cancel_only_drawdown_pct: float = 0.25
    kill_switch_drawdown_pct: float = 0.35
    emergency_volatility_bps: float = 150.0
    emergency_toxicity_score: float = 1.20
    allow_short: bool = True

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "RiskLimits":
        if not raw:
            return cls()
        kwargs: Dict[str, Any] = {}
        for field_name in cls.__dataclass_fields__.keys():  # type: ignore[attr-defined]
            if field_name in raw:
                kwargs[field_name] = raw[field_name]
        return cls(**kwargs)


@dataclass(frozen=True)
class PreTradeDecision:
    allowed: bool
    approved_qty: float
    mode: RiskMode
    reason: str = ""
    clipped: bool = False


@dataclass
class RiskState:
    mode: RiskMode = RiskMode.NORMAL
    peak_equity: float = 0.0
    current_drawdown_pct: float = 0.0
    realized_vol_bps: float = 0.0
    toxicity_score: float = 0.0
    last_mode_reason: str = ""
    last_order_ts: int = 0
    mode_updated_ts: int = 0
    telemetry: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RiskSnapshot:
    ts: int
    mode: str
    drawdown_pct: float
    realized_vol_bps: float
    toxicity_score: float
    last_reason: str
