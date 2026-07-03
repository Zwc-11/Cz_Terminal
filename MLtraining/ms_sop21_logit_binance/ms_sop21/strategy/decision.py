from __future__ import annotations

import dataclasses

from ms_sop21.model.calibration import ThresholdBandit


@dataclasses.dataclass
class Decision:
    ts_ms: int
    can_trade: bool
    direction: int
    p60: float
    p300: float
    p_final: float
    ev: float
    p_min: float
    ev_min: float
    u: float
    d: float
    arm_idx: int
    reason: str
    reason_detail: dict = dataclasses.field(default_factory=dict)


class DecisionEngine:
    def __init__(
        self,
        threshold_arms: list[tuple[float, float]],
        c_u: float,
        c_d: float,
        clip_min_pct: float,
        clip_max_pct: float,
        w_flow: float = 0.7,
        w_mp: float = 0.6,
        w_paper_micro: float = 0.45,
        w_paper_nn: float = 0.35,
        w_paper_lasso: float = 0.30,
        paper_consensus_min: int = 0,
    ) -> None:
        self.bandit = ThresholdBandit(arms=threshold_arms)
        self.c_u = c_u
        self.c_d = c_d
        self.clip_min_pct = clip_min_pct
        self.clip_max_pct = clip_max_pct
        self.w_flow = w_flow
        self.w_mp = w_mp
        self.w_paper_micro = w_paper_micro
        self.w_paper_nn = w_paper_nn
        self.w_paper_lasso = w_paper_lasso
        self.paper_consensus_min = max(0, int(paper_consensus_min))
        self.current_arm = self.bandit.select_arm()

    def _barriers(self, rv300: float) -> tuple[float, float]:
        u = self.c_u * rv300
        d = self.c_d * rv300
        u = min(self.clip_max_pct, max(self.clip_min_pct, u))
        d = min(self.clip_max_pct, max(self.clip_min_pct, d))
        return u, d

    def evaluate(
        self,
        ts_ms: int,
        features: dict[str, float],
        p60: float,
        p300: float,
        p_final: float,
        rv300: float,
    ) -> Decision:
        arm_idx = self.current_arm
        p_min, ev_min = self.bandit.arms[arm_idx]
        u, d = self._barriers(rv300=rv300)

        hawkes_imb = float(features.get("hawkes_imb_60", 0.0))
        ofi = float(features.get("ofi_60", 0.0))
        mp = float(features.get("micropressure_60", 0.0))
        paper_micro = float(features.get("paper_micro_signal", 0.0))
        paper_nn = float(features.get("paper_nn_signal", 0.0))
        paper_lasso = float(features.get("paper_lasso_signal", 0.0))

        component_scores = {
            "hawkes_imb_60": hawkes_imb,
            "ofi_60": self.w_flow * ofi,
            "micropressure_60": self.w_mp * mp,
            "paper_micro_signal": self.w_paper_micro * paper_micro,
            "paper_nn_signal": self.w_paper_nn * paper_nn,
            "paper_lasso_signal": self.w_paper_lasso * paper_lasso,
        }
        direction_score = (
            component_scores["hawkes_imb_60"]
            + component_scores["ofi_60"]
            + component_scores["micropressure_60"]
            + component_scores["paper_micro_signal"]
            + component_scores["paper_nn_signal"]
            + component_scores["paper_lasso_signal"]
        )
        direction = 1 if direction_score >= 0 else -1

        ev = p_final * u - (1.0 - p_final) * d
        top_driver = max(component_scores.items(), key=lambda kv: abs(kv[1]))[0]
        reason_detail = {
            "direction_score": direction_score,
            "direction_label": "long" if direction > 0 else "short",
            "top_driver": top_driver,
            "components": component_scores,
            "book_stable": float(features.get("book_stable", 0.0)),
            "latency_ok": float(features.get("latency_ok", 0.0)),
            "spread_ok": float(features.get("spread_ok", 0.0)),
            "p_final": p_final,
            "p_threshold": p_min,
            "ev": ev,
            "ev_threshold": ev_min,
            "rv300": rv300,
            "barrier_u": u,
            "barrier_d": d,
        }

        if self.paper_consensus_min > 0:
            agreement = abs(paper_micro + paper_nn + paper_lasso)
            if agreement < float(self.paper_consensus_min):
                reason_detail["paper_agreement"] = agreement
                return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "paper_no_consensus", reason_detail)

        if float(features.get("book_stable", 0.0)) < 0.5:
            return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "book_not_stable", reason_detail)
        if float(features.get("latency_ok", 0.0)) < 0.5:
            return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "latency_not_ok", reason_detail)
        if float(features.get("spread_ok", 0.0)) < 0.5:
            return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "spread_not_ok", reason_detail)
        if p_final < p_min:
            return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "p_below_threshold", reason_detail)
        if ev < ev_min:
            return Decision(ts_ms, False, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "ev_below_threshold", reason_detail)

        return Decision(ts_ms, True, direction, p60, p300, p_final, ev, p_min, ev_min, u, d, arm_idx, "ok", reason_detail)

    def on_trade_closed(self, arm_idx: int, pnl: float) -> None:
        self.bandit.update(arm_idx=arm_idx, reward=pnl)
        self.current_arm = self.bandit.select_arm()
