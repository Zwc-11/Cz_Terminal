from __future__ import annotations

import dataclasses
import math
from typing import Mapping


def _clip(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


def _sign(x: float, threshold: float) -> float:
    if x > threshold:
        return 1.0
    if x < -threshold:
        return -1.0
    return 0.0


def _sigmoid(x: float) -> float:
    z = _clip(x, -40.0, 40.0)
    return 1.0 / (1.0 + math.exp(-z))


@dataclasses.dataclass
class PaperStrategyOutput:
    micro_score: float
    micro_signal: float
    nn_score: float
    nn_signal: float
    lasso_score: float
    lasso_signal: float
    ensemble_score: float
    ensemble_signal: float
    ensemble_prob_long: float

    def as_features(self) -> dict[str, float]:
        return {
            "paper_micro_score": float(self.micro_score),
            "paper_micro_signal": float(self.micro_signal),
            "paper_nn_score": float(self.nn_score),
            "paper_nn_signal": float(self.nn_signal),
            "paper_lasso_score": float(self.lasso_score),
            "paper_lasso_signal": float(self.lasso_signal),
            "paper_ensemble_score": float(self.ensemble_score),
            "paper_ensemble_signal": float(self.ensemble_signal),
            "paper_ensemble_prob": float(self.ensemble_prob_long),
        }


class PaperStrategyHeads:
    """
    Fast live proxies for the three paper strategies already implemented in Backtesting:
    - Explainable microstructure (arXiv:2602.00776)
    - Neural network trading strategy (Soft Computing 2026)
    - Lasso-type factor model (RIBAF 2026)
    """

    def __init__(
        self,
        *,
        w_micro: float = 0.45,
        w_nn: float = 0.30,
        w_lasso: float = 0.25,
        micro_threshold: float = 0.16,
        nn_threshold: float = 0.16,
        lasso_threshold: float = 0.16,
        ensemble_threshold: float = 0.14,
    ) -> None:
        w_sum = max(1e-9, w_micro + w_nn + w_lasso)
        self.w_micro = float(w_micro) / w_sum
        self.w_nn = float(w_nn) / w_sum
        self.w_lasso = float(w_lasso) / w_sum
        self.micro_threshold = float(micro_threshold)
        self.nn_threshold = float(nn_threshold)
        self.lasso_threshold = float(lasso_threshold)
        self.ensemble_threshold = float(ensemble_threshold)

    def evaluate(self, features: Mapping[str, float]) -> PaperStrategyOutput:
        ofi60 = _clip(float(features.get("ofi_60", 0.0)), -1.5, 1.5)
        ofi300 = _clip(float(features.get("ofi_300", 0.0)), -1.5, 1.5)
        mp60 = _clip(float(features.get("micropressure_60", 0.0)) * 1000.0, -2.0, 2.0)
        hawkes60 = _clip(float(features.get("hawkes_imb_60", 0.0)), -1.5, 1.5)
        spread60_bps = _clip(float(features.get("spread_60", 0.0)) * 10_000.0, 0.0, 40.0)
        spread300_bps = _clip(float(features.get("spread_300", 0.0)) * 10_000.0, 0.0, 40.0)
        rv300_pct = _clip(float(features.get("rv_300", 0.0)) * 100.0, 0.0, 25.0)
        absorption60 = float(features.get("absorption_60", 0.0))
        absorption300 = float(features.get("absorption_300", 0.0))
        pers60 = _clip(float(features.get("pers_60", 0.0)), -1.0, 1.0)
        pers300 = _clip(float(features.get("pers_300", 0.0)), -1.0, 1.0)
        run60 = _clip(float(features.get("runmax_60", 0.0)) / 12.0, 0.0, 2.0)
        run300 = _clip(float(features.get("runmax_300", 0.0)) / 24.0, 0.0, 2.0)
        basis60 = _clip(float(features.get("basis_60", 0.0)) * 500.0, -2.0, 2.0)
        impact60 = _clip(float(features.get("impact_kappa_60", 0.0)) * 10.0, -5.0, 5.0)
        obi_delta = _clip(float(features.get("obi5_60", 0.0)) - float(features.get("obi20_60", 0.0)), -2.0, 2.0)

        abs_ratio = (absorption60 - absorption300) / (abs(absorption300) + 1e-9)
        abs_ratio = _clip(abs_ratio, -4.0, 4.0)

        # 1) Explainable microstructure head
        micro_raw = (
            1.20 * ofi60
            + 0.90 * mp60
            + 0.70 * hawkes60
            + 0.20 * abs_ratio
            - 0.06 * max(0.0, spread60_bps - 2.0)
            - 0.03 * max(0.0, rv300_pct - 0.7)
        )
        micro_score = math.tanh(0.80 * micro_raw)
        micro_signal = _sign(micro_score, self.micro_threshold)

        # 2) NN-pattern head (candlestick/indicator proxy from live microstructure state)
        nn_raw = (
            0.55 * ofi300
            + 0.35 * pers60
            + 0.30 * run60
            + 0.30 * obi_delta
            - 0.25 * basis60
            + 0.20 * hawkes60
            - 0.03 * spread300_bps
        )
        nn_score = math.tanh(0.75 * nn_raw)
        nn_signal = _sign(nn_score, self.nn_threshold)

        # 3) Lasso-factor head (sparse factor-style proxy)
        lasso_raw = (
            0.52 * ofi300
            + 0.34 * pers300
            + 0.22 * run300
            - 0.42 * (-ofi60)  # REV1 proxy
            - 0.20 * rv300_pct
            - 0.12 * spread300_bps
            - 0.18 * impact60
        )
        lasso_score = math.tanh(0.65 * lasso_raw)
        lasso_signal = _sign(lasso_score, self.lasso_threshold)

        vote_sum = micro_signal + nn_signal + lasso_signal
        ensemble_raw = (
            self.w_micro * micro_score
            + self.w_nn * nn_score
            + self.w_lasso * lasso_score
        )
        if abs(vote_sum) >= 2:
            ensemble_raw += 0.08 * (1.0 if vote_sum > 0 else -1.0)

        ensemble_score = _clip(ensemble_raw, -1.0, 1.0)
        ensemble_signal = _sign(ensemble_score, self.ensemble_threshold)
        ensemble_prob_long = _sigmoid(2.4 * ensemble_score)

        return PaperStrategyOutput(
            micro_score=float(micro_score),
            micro_signal=float(micro_signal),
            nn_score=float(nn_score),
            nn_signal=float(nn_signal),
            lasso_score=float(lasso_score),
            lasso_signal=float(lasso_signal),
            ensemble_score=float(ensemble_score),
            ensemble_signal=float(ensemble_signal),
            ensemble_prob_long=float(ensemble_prob_long),
        )
