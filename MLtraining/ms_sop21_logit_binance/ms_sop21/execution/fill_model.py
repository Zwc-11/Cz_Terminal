from __future__ import annotations

from dataclasses import dataclass


EPS = 1e-12


@dataclass
class Fill:
    price: float
    slippage_frac: float
    fee: float


class FillModel:
    def __init__(self, taker_fee: float = 0.0005, slip_min_frac: float = 0.0001, impact_coeff: float = 0.15) -> None:
        self.taker_fee = taker_fee
        self.slip_min_frac = slip_min_frac
        self.impact_coeff = impact_coeff

    def _slippage_frac(self, spread_frac: float, notional: float, depth_near_qty: float, mid: float) -> float:
        depth_notional = max(depth_near_qty * max(mid, 1e-9), 1e-6)
        impact = self.impact_coeff * (notional / depth_notional)
        return max(spread_frac * 0.5, self.slip_min_frac) + impact

    def fill_price(
        self,
        order_side: int,
        bid: float,
        ask: float,
        mid: float,
        spread_frac: float,
        depth_near_qty: float,
        notional: float,
    ) -> Fill:
        """
        order_side: +1 buy, -1 sell.
        """
        slip = self._slippage_frac(
            spread_frac=spread_frac,
            notional=notional,
            depth_near_qty=depth_near_qty,
            mid=mid,
        )

        if order_side > 0:
            ref = ask if ask > 0 else mid
            price = ref * (1.0 + slip)
        else:
            ref = bid if bid > 0 else mid
            price = ref * (1.0 - slip)

        fee = abs(notional) * self.taker_fee
        return Fill(price=price, slippage_frac=slip, fee=fee)
