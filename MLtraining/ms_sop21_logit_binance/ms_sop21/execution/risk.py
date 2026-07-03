from __future__ import annotations

import datetime as dt


class RiskManager:
    def __init__(
        self,
        daily_loss_u_limit: float = 50.0,
        daily_kill_consecutive_fails: int = 3,
    ) -> None:
        self.daily_loss_u_limit = daily_loss_u_limit
        self.daily_kill_consecutive_fails = daily_kill_consecutive_fails

        self.current_day: dt.date | None = None
        self.daily_realized_pnl = 0.0
        self.daily_loss_units = 0.0
        self.consecutive_losses = 0
        self.daily_kill = False

    def _roll_day_if_needed(self, ts_ms: int) -> None:
        day = dt.datetime.fromtimestamp(ts_ms / 1000.0, dt.timezone.utc).date()
        if self.current_day is None or day != self.current_day:
            self.current_day = day
            self.daily_realized_pnl = 0.0
            self.daily_loss_units = 0.0
            self.consecutive_losses = 0
            self.daily_kill = False

    def on_trade_closed(self, ts_ms: int, trade) -> None:
        self._roll_day_if_needed(ts_ms=ts_ms)
        self.daily_realized_pnl += trade.realized_pnl

        if trade.realized_pnl < 0:
            self.consecutive_losses += 1
            if trade.u_ref_notional > 0:
                self.daily_loss_units += abs(trade.realized_pnl) / trade.u_ref_notional
        else:
            self.consecutive_losses = 0

        if self.daily_loss_units >= self.daily_loss_u_limit:
            self.daily_kill = True
        if self.consecutive_losses >= self.daily_kill_consecutive_fails:
            self.daily_kill = True
