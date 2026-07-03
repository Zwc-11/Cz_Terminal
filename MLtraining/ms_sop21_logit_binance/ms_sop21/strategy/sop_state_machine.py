from __future__ import annotations

from dataclasses import dataclass

from ms_sop21.strategy.decision import Decision


@dataclass
class EntryEvent:
    trade_id: str
    direction: int
    ts_ms: int
    u: float
    d: float
    arm_idx: int
    p60: float
    p300: float
    p_final: float


class SOPState:
    ARMED = "ARMED"
    TRIGGER = "TRIGGER"
    COMMIT = "COMMIT"
    JUDGMENT = "JUDGMENT"
    HARVEST = "HARVEST"
    COOLDOWN = "COOLDOWN"
    DAILY_KILL = "DAILY_KILL"


class SOPStateMachine:
    def __init__(
        self,
        broker,
        risk_manager,
        stable_direction_seconds: int = 4,
        judgment_seconds: int = 180,
        judgment_progress_frac_of_d: float = 0.6,
        p_exit: float = 0.48,
        cooldown_seconds: int = 900,
        trailing_frac: float = 0.002,
    ) -> None:
        self.broker = broker
        self.risk = risk_manager
        self.state = SOPState.ARMED
        self.stable_direction_seconds = stable_direction_seconds
        self.judgment_seconds = judgment_seconds
        self.judgment_progress_frac_of_d = judgment_progress_frac_of_d
        self.p_exit = p_exit
        self.cooldown_seconds = cooldown_seconds
        self.trailing_frac = trailing_frac

        self.trigger_direction = 0
        self.trigger_count = 0
        self.cooldown_until_ms = 0

        self.entry_ts_ms = 0
        self.judgment_cut_done = False
        self.harvest_partial_done = False
        self.last_entry_decision: Decision | None = None
        self.last_entry_arm_idx = 0

    def _reset_trigger(self) -> None:
        self.trigger_direction = 0
        self.trigger_count = 0

    def step(self, ts_ms: int, decision: Decision, features: dict[str, float], market_ctx: dict[str, float]) -> list[EntryEvent]:
        events: list[EntryEvent] = []

        if self.state == SOPState.DAILY_KILL:
            return events

        if self.risk.daily_kill:
            self.state = SOPState.DAILY_KILL
            return events

        if self.state == SOPState.COOLDOWN:
            if ts_ms >= self.cooldown_until_ms:
                self.state = SOPState.ARMED
            else:
                return events

        if self.broker.position is None and self.state in (SOPState.JUDGMENT, SOPState.HARVEST, SOPState.COMMIT):
            self.state = SOPState.ARMED
            self._reset_trigger()

        if self.broker.position is None and self.state == SOPState.ARMED:
            if decision.can_trade:
                if decision.direction == self.trigger_direction:
                    self.trigger_count += 1
                else:
                    self.trigger_direction = decision.direction
                    self.trigger_count = 1

                if self.trigger_count >= self.stable_direction_seconds:
                    self.state = SOPState.TRIGGER
            else:
                self._reset_trigger()

        if self.broker.position is None and self.state == SOPState.TRIGGER:
            self.state = SOPState.COMMIT

        if self.broker.position is None and self.state == SOPState.COMMIT:
            opened = self.broker.open_position(
                direction=decision.direction,
                ts_ms=ts_ms,
                market_ctx=market_ctx,
                u=decision.u,
                d=decision.d,
                arm_idx=decision.arm_idx,
                p60=decision.p60,
                p300=decision.p300,
                p_final=decision.p_final,
            )
            if opened is not None:
                self.state = SOPState.JUDGMENT
                self.entry_ts_ms = ts_ms
                self.last_entry_decision = decision
                self.last_entry_arm_idx = decision.arm_idx
                self.judgment_cut_done = False
                self.harvest_partial_done = False
                events.append(
                    EntryEvent(
                        trade_id=opened.trade_id,
                        direction=opened.direction,
                        ts_ms=ts_ms,
                        u=decision.u,
                        d=decision.d,
                        arm_idx=decision.arm_idx,
                        p60=decision.p60,
                        p300=decision.p300,
                        p_final=decision.p_final,
                    )
                )
            else:
                self.state = SOPState.ARMED
            self._reset_trigger()

        if self.broker.position is not None and self.state == SOPState.JUDGMENT:
            elapsed_s = (ts_ms - self.entry_ts_ms) / 1000.0
            pos = self.broker.position
            mark = market_ctx.get("mark", market_ctx.get("mid", 0.0))
            progress = 0.0
            if pos.entry_price > 0 and mark > 0:
                progress = pos.direction * (mark - pos.entry_price) / pos.entry_price

            if (
                not self.judgment_cut_done
                and elapsed_s >= self.judgment_seconds
                and self.last_entry_decision is not None
                and progress < self.judgment_progress_frac_of_d * self.last_entry_decision.d
            ):
                self.broker.reduce_position(fraction=0.7, ts_ms=ts_ms, market_ctx=market_ctx, reason="judgment_cut")
                self.judgment_cut_done = True

            if decision.p_final < self.p_exit:
                self.broker.reduce_position(fraction=0.5, ts_ms=ts_ms, market_ctx=market_ctx, reason="probability_collapse")

            if elapsed_s >= self.judgment_seconds:
                self.state = SOPState.HARVEST

        if self.broker.position is not None and self.state == SOPState.HARVEST:
            hawkes_decay = abs(float(features.get("hawkes_imb_60", 0.0))) < 0.05
            absorption_flip = float(features.get("absorption_60", 0.0)) > 1.2 * float(features.get("absorption_300", 0.0) + 1e-12)
            if not self.harvest_partial_done and hawkes_decay and absorption_flip:
                self.broker.reduce_position(fraction=0.5, ts_ms=ts_ms, market_ctx=market_ctx, reason="harvest_partial")
                self.broker.enable_trailing_stop(self.trailing_frac)
                self.harvest_partial_done = True

        return events

    def on_trade_closed(self, ts_ms: int, closed_trade) -> None:
        self.risk.on_trade_closed(ts_ms=ts_ms, trade=closed_trade)

        if self.risk.daily_kill:
            self.state = SOPState.DAILY_KILL
            return

        if self.risk.consecutive_losses >= 2:
            self.state = SOPState.COOLDOWN
            self.cooldown_until_ms = ts_ms + self.cooldown_seconds * 1000
            return

        self.state = SOPState.ARMED
        self._reset_trigger()
