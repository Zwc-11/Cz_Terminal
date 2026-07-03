from __future__ import annotations

from dataclasses import dataclass


@dataclass
class LabelResult:
    trial_id: str
    horizon_s: int
    y: int
    reason: str
    ts_ms: int


@dataclass
class PendingBarrier:
    trial_id: str
    horizon_s: int
    direction: int
    p0: float
    u: float
    d: float
    start_ts_ms: int
    resolved: bool = False


class TripleBarrierLabeler:
    """Online triple-barrier labels for horizons 60s and 300s."""

    def __init__(self, horizons_s: tuple[int, int] = (60, 300)) -> None:
        self.horizons_s = tuple(sorted(horizons_s))
        self._pending: list[PendingBarrier] = []

    def add_trial(self, trial_id: str, direction: int, p0: float, u: float, d: float, ts_ms: int) -> None:
        for h in self.horizons_s:
            self._pending.append(
                PendingBarrier(
                    trial_id=trial_id,
                    horizon_s=h,
                    direction=1 if direction >= 0 else -1,
                    p0=p0,
                    u=u,
                    d=d,
                    start_ts_ms=ts_ms,
                )
            )

    def update(self, ts_ms: int, mark_price: float) -> list[LabelResult]:
        finalized: list[LabelResult] = []
        for p in self._pending:
            if p.resolved:
                continue

            elapsed_s = (ts_ms - p.start_ts_ms) / 1000.0
            if p.direction > 0:
                up = p.p0 * (1.0 + p.u)
                dn = p.p0 * (1.0 - p.d)
                hit_profit = mark_price >= up
                hit_loss = mark_price <= dn
            else:
                # Reverse direction: profit is lower.
                dn_profit = p.p0 * (1.0 - p.u)
                up_loss = p.p0 * (1.0 + p.d)
                hit_profit = mark_price <= dn_profit
                hit_loss = mark_price >= up_loss

            if hit_profit and hit_loss:
                # Conservative tie-break.
                p.resolved = True
                finalized.append(LabelResult(p.trial_id, p.horizon_s, 0, "both_hit", ts_ms))
                continue

            if hit_profit:
                p.resolved = True
                finalized.append(LabelResult(p.trial_id, p.horizon_s, 1, "profit_barrier", ts_ms))
                continue

            if hit_loss:
                p.resolved = True
                finalized.append(LabelResult(p.trial_id, p.horizon_s, 0, "loss_barrier", ts_ms))
                continue

            if elapsed_s >= p.horizon_s:
                p.resolved = True
                finalized.append(LabelResult(p.trial_id, p.horizon_s, 0, "time_expiry", ts_ms))

        if finalized:
            self._pending = [x for x in self._pending if not x.resolved]

        return finalized
