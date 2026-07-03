from __future__ import annotations

from collections import deque
from dataclasses import asdict
import math
from typing import Deque, Dict, Optional

import numpy as np

from bmxbt.risk.models import PreTradeDecision, RiskLimits, RiskMode, RiskSnapshot, RiskState


class RealTimeRiskEngine:
    def __init__(self, limits: RiskLimits):
        self.limits = limits
        self.state = RiskState()
        self._order_ts: Deque[int] = deque()
        self._returns: Deque[float] = deque(maxlen=300)
        self._last_price: float = 0.0
        self._last_mode_check_ts: int = 0

    def _trim_order_rate_window(self, ts: int) -> None:
        cutoff = ts - 60_000
        while self._order_ts and self._order_ts[0] < cutoff:
            self._order_ts.popleft()

    def _set_mode(self, ts: int, mode: RiskMode, reason: str) -> None:
        if self.state.mode == mode:
            return
        self.state.mode = mode
        self.state.last_mode_reason = reason
        self.state.mode_updated_ts = ts

    def _risk_mode_from_stats(self, drawdown_pct: float, vol_bps: float, toxicity: float) -> tuple[RiskMode, str]:
        if drawdown_pct >= self.limits.kill_switch_drawdown_pct:
            return RiskMode.HALTED, "kill_switch_drawdown"
        if drawdown_pct >= self.limits.cancel_only_drawdown_pct:
            return RiskMode.CANCEL_ONLY, "cancel_only_drawdown"
        if drawdown_pct >= self.limits.reduce_only_drawdown_pct:
            return RiskMode.REDUCE_ONLY, "reduce_only_drawdown"
        if vol_bps >= self.limits.emergency_volatility_bps * 1.40 or toxicity >= self.limits.emergency_toxicity_score * 1.40:
            return RiskMode.CANCEL_ONLY, "emergency_volatility_or_toxicity"
        if vol_bps >= self.limits.emergency_volatility_bps or toxicity >= self.limits.emergency_toxicity_score:
            return RiskMode.REDUCE_ONLY, "risk_shield_vol_toxicity"
        return RiskMode.NORMAL, "normal"

    def on_market(
        self,
        *,
        ts: int,
        price: float,
        spread_bps: float = 0.0,
        imbalance: float = 0.0,
        trade_qty: float = 0.0,
    ) -> None:
        if price <= 0:
            return
        if self._last_price > 0:
            ret = math.log(max(price, 1e-12) / max(self._last_price, 1e-12))
            self._returns.append(ret)
            if len(self._returns) > 4:
                r = np.asarray(self._returns, dtype=float)
                vol_bps = float(np.std(r[-120:]) * 10_000.0)
            else:
                vol_bps = 0.0
            abs_ret_bps = abs(ret) * 10_000.0
            qty_factor = min(max(float(trade_qty), 0.0), 25.0) / 25.0
            toxicity = abs_ret_bps * (1.0 + max(spread_bps, 0.0) / 20.0) * (1.0 + abs(float(imbalance))) * (0.7 + qty_factor)
            toxicity = toxicity / 100.0
            self.state.realized_vol_bps = vol_bps
            self.state.toxicity_score = toxicity
            self.state.telemetry["spread_bps"] = float(spread_bps)
            self.state.telemetry["imbalance"] = float(imbalance)
        self._last_price = price

        # Avoid mode thrash on every single event.
        if ts - self._last_mode_check_ts < 200:
            return
        self._last_mode_check_ts = ts
        next_mode, reason = _safe_mode(
            self._risk_mode_from_stats(
                self.state.current_drawdown_pct,
                self.state.realized_vol_bps,
                self.state.toxicity_score,
            )
        )
        if next_mode == RiskMode.NORMAL and self.state.mode in {RiskMode.REDUCE_ONLY, RiskMode.CANCEL_ONLY}:
            # Require cooler market before auto-restoring.
            if (
                self.state.realized_vol_bps < self.limits.emergency_volatility_bps * 0.70
                and self.state.toxicity_score < self.limits.emergency_toxicity_score * 0.70
                and self.state.current_drawdown_pct < self.limits.reduce_only_drawdown_pct * 0.70
            ):
                self._set_mode(ts, next_mode, reason)
            return
        if next_mode in {RiskMode.REDUCE_ONLY, RiskMode.CANCEL_ONLY, RiskMode.HALTED}:
            self._set_mode(ts, next_mode, reason)

    def on_equity(self, *, ts: int, equity: float) -> None:
        if equity <= 0:
            self.state.current_drawdown_pct = 1.0
            self._set_mode(ts, RiskMode.HALTED, "equity_non_positive")
            return
        if equity > self.state.peak_equity:
            self.state.peak_equity = equity
        if self.state.peak_equity > 0:
            self.state.current_drawdown_pct = max((self.state.peak_equity - equity) / self.state.peak_equity, 0.0)
        next_mode, reason = _safe_mode(
            self._risk_mode_from_stats(
                self.state.current_drawdown_pct,
                self.state.realized_vol_bps,
                self.state.toxicity_score,
            )
        )
        if next_mode in {RiskMode.REDUCE_ONLY, RiskMode.CANCEL_ONLY, RiskMode.HALTED}:
            self._set_mode(ts, next_mode, reason)
        elif next_mode == RiskMode.NORMAL and self.state.mode != RiskMode.HALTED:
            self._set_mode(ts, RiskMode.NORMAL, reason)

    def _is_reducing(self, side: int, qty: float, position_qty: float) -> bool:
        if position_qty == 0:
            return False
        if position_qty > 0 and side < 0:
            return qty > 0
        if position_qty < 0 and side > 0:
            return qty > 0
        return False

    def evaluate_pre_trade(
        self,
        *,
        ts: int,
        side: int,
        qty: float,
        order_type: str,
        limit_price: Optional[float],
        reference_price: float,
        position_qty: float,
        equity: float,
    ) -> PreTradeDecision:
        if qty <= 0:
            return PreTradeDecision(False, 0.0, self.state.mode, "qty_non_positive")
        if side == 0:
            return PreTradeDecision(False, 0.0, self.state.mode, "side_zero")

        mode = self.state.mode
        if mode == RiskMode.HALTED:
            return PreTradeDecision(False, 0.0, mode, "kill_switch_halted")
        if mode == RiskMode.CANCEL_ONLY:
            return PreTradeDecision(False, 0.0, mode, "cancel_only_mode")
        if mode == RiskMode.REDUCE_ONLY and not self._is_reducing(side, qty, position_qty):
            return PreTradeDecision(False, 0.0, mode, "reduce_only_mode")

        if not self.limits.allow_short and side < 0 and position_qty <= 0:
            return PreTradeDecision(False, 0.0, mode, "short_not_allowed")

        self._trim_order_rate_window(ts)
        if self.limits.min_order_interval_ms > 0 and self.state.last_order_ts > 0:
            if ts - self.state.last_order_ts < self.limits.min_order_interval_ms:
                return PreTradeDecision(False, 0.0, mode, "min_order_interval")
        if self.limits.max_orders_per_min > 0 and len(self._order_ts) >= self.limits.max_orders_per_min:
            return PreTradeDecision(False, 0.0, mode, "order_rate_limit")

        approved = float(qty)
        clipped = False

        if self.limits.max_order_qty > 0 and approved > self.limits.max_order_qty:
            approved = float(self.limits.max_order_qty)
            clipped = True

        if reference_price > 0 and self.limits.max_notional_per_order > 0:
            max_qty_by_notional = self.limits.max_notional_per_order / reference_price
            if approved > max_qty_by_notional:
                approved = float(max_qty_by_notional)
                clipped = True

        if self.limits.max_abs_position_qty > 0:
            max_abs = float(self.limits.max_abs_position_qty)
            if position_qty * side >= 0:
                allowed_add = max(max_abs - abs(position_qty), 0.0)
                if approved > allowed_add:
                    approved = allowed_add
                    clipped = True
            else:
                closing_qty = min(abs(position_qty), approved)
                remaining = max(approved - closing_qty, 0.0)
                remaining = min(remaining, max_abs)
                next_qty = closing_qty + remaining
                if next_qty < approved:
                    approved = next_qty
                    clipped = True

        if reference_price > 0 and equity > 0 and self.limits.max_leverage > 0:
            projected = position_qty + side * approved
            proj_lev = abs(projected * reference_price) / max(equity, 1e-12)
            if proj_lev > self.limits.max_leverage:
                max_abs_pos = (self.limits.max_leverage * equity) / reference_price
                if position_qty * side >= 0:
                    approved = max(max_abs_pos - abs(position_qty), 0.0)
                else:
                    close_first = min(abs(position_qty), approved)
                    rem = max(approved - close_first, 0.0)
                    rem = min(rem, max_abs_pos)
                    approved = close_first + rem
                clipped = True

        if order_type == "limit" and limit_price and limit_price > 0 and reference_price > 0:
            if self.limits.max_limit_deviation_bps > 0:
                deviation_bps = abs(limit_price - reference_price) / reference_price * 10_000.0
                if deviation_bps > self.limits.max_limit_deviation_bps:
                    return PreTradeDecision(False, 0.0, mode, "limit_price_deviation")

        if approved <= 0:
            return PreTradeDecision(False, 0.0, mode, "risk_clipped_to_zero")
        if clipped:
            return PreTradeDecision(True, approved, mode, "risk_clipped", clipped=True)
        return PreTradeDecision(True, approved, mode, "")

    def on_order_accepted(self, ts: int) -> None:
        self._order_ts.append(ts)
        self.state.last_order_ts = ts

    def snapshot(self, ts: int) -> RiskSnapshot:
        return RiskSnapshot(
            ts=int(ts),
            mode=self.state.mode.value,
            drawdown_pct=float(self.state.current_drawdown_pct),
            realized_vol_bps=float(self.state.realized_vol_bps),
            toxicity_score=float(self.state.toxicity_score),
            last_reason=str(self.state.last_mode_reason),
        )

    def snapshot_dict(self, ts: int) -> Dict[str, float | str]:
        return asdict(self.snapshot(ts))

    def should_cancel_orders(self) -> bool:
        return self.state.mode in {RiskMode.CANCEL_ONLY, RiskMode.HALTED}


def _safe_mode(value: tuple[RiskMode, str]) -> tuple[RiskMode, str]:
    mode, reason = value
    if not isinstance(mode, RiskMode):
        return RiskMode.NORMAL, "normal"
    return mode, reason
