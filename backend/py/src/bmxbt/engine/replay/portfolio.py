from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict

from bmxbt.engine.replay.models import Fill


@dataclass
class PositionState:
    qty: float = 0.0
    avg_price: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0
    fees_open: float = 0.0


@dataclass
class PortfolioState:
    cash: float
    position: PositionState = field(default_factory=PositionState)
    fees_paid: float = 0.0
    funding_paid: float = 0.0

    def mark(self, price: float) -> float:
        if self.position.qty == 0:
            self.position.unrealized_pnl = 0.0
        else:
            self.position.unrealized_pnl = (price - self.position.avg_price) * self.position.qty
        return self.cash + self.position.qty * price

    def apply_funding(self, rate: float, mark_price: float) -> float:
        """Accrue perpetual funding on the open position at settlement.

        Convention: a LONG pays when the rate is positive (cash out); a SHORT
        receives it. Returns the signed payment (positive = paid out of cash).
        A flat position, zero rate, or zero mark all yield a zero payment.
        """
        payment = self.position.qty * mark_price * rate
        self.cash -= payment
        self.funding_paid += payment
        return payment

    def apply_fill(self, fill: Fill) -> Dict[str, float]:
        side = fill.side
        qty = fill.qty
        price = fill.price
        fee = fill.fee

        self.fees_paid += fee
        pnl = 0.0

        pos = self.position.qty
        if pos == 0 or (pos > 0 and side > 0) or (pos < 0 and side < 0):
            total_qty = abs(pos) + qty
            if total_qty > 0:
                self.position.avg_price = (
                    abs(pos) * self.position.avg_price + qty * price
                ) / total_qty
            self.position.qty = pos + side * qty
            self.position.fees_open += fee
        else:
            # Closing or reversing.
            closing_qty = min(abs(pos), qty)
            direction = 1 if pos > 0 else -1
            fee_alloc = 0.0
            if abs(pos) > 0:
                fee_alloc = self.position.fees_open * (closing_qty / abs(pos))
                self.position.fees_open -= fee_alloc
            pnl = (price - self.position.avg_price) * closing_qty * direction
            fee_close = fee * (closing_qty / qty) if qty > 0 else fee
            self.position.realized_pnl += pnl - fee_alloc - fee_close
            remaining_qty = qty - closing_qty
            if abs(pos) == closing_qty:
                if remaining_qty > 0:
                    self.position.qty = side * remaining_qty
                    self.position.avg_price = price
                    self.position.fees_open = fee * (remaining_qty / qty) if qty > 0 else 0.0
                else:
                    self.position.qty = 0.0
                    self.position.avg_price = 0.0
                    self.position.fees_open = 0.0
            else:
                self.position.qty = pos + side * qty

        self.cash -= side * qty * price + fee
        return {
            "pnl": pnl,
            "position": self.position.qty,
            "avg_price": self.position.avg_price,
            "realized_pnl": self.position.realized_pnl,
            "unrealized_pnl": self.position.unrealized_pnl,
            "fees_paid": self.fees_paid,
        }
