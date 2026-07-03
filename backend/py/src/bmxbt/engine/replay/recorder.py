from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class ReplayRecorder:
    max_equity_points: int = 2000
    equity_points: List[Dict[str, float]] = field(default_factory=list)
    blotter: List[Dict[str, float]] = field(default_factory=list)
    positions: List[Dict[str, float]] = field(default_factory=list)
    fills: List[Dict[str, float]] = field(default_factory=list)
    risk_events: List[Dict[str, Any]] = field(default_factory=list)

    def record_equity(self, ts: int, equity: float, drawdown: Optional[float] = None) -> None:
        self.equity_points.append({"ts": ts, "equity": equity, "drawdown": drawdown or 0.0})
        if len(self.equity_points) > self.max_equity_points:
            self.equity_points = self.equity_points[-self.max_equity_points :]

    def record_position(self, ts: int, qty: float, avg_price: float, unrealized_pnl: float) -> None:
        self.positions.append(
            {
                "ts": ts,
                "position_qty": qty,
                "avg_price": avg_price,
                "unrealized_pnl": unrealized_pnl,
            }
        )

    def record_fill(
        self,
        ts: int,
        side: str,
        qty: float,
        price: float,
        fee: float,
        pnl: float,
        position: float,
    ) -> Dict[str, float]:
        row = {
            "ts": ts,
            "side": side,
            "qty": qty,
            "price": price,
            "fee": fee,
            "pnl": pnl,
            "position": position,
        }
        self.blotter.append(row)
        self.fills.append(row)
        return row

    def record_risk_event(self, payload: Dict[str, Any]) -> None:
        self.risk_events.append(payload)
