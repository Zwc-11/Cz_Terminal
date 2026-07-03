from __future__ import annotations

from ms_sop21.strategy.decision import DecisionEngine


def _base_features() -> dict[str, float]:
    return {
        "book_stable": 1.0,
        "latency_ok": 1.0,
        "spread_ok": 1.0,
        "hawkes_imb_60": 0.0,
        "ofi_60": 0.0,
        "micropressure_60": 0.0,
        "paper_micro_signal": 0.0,
        "paper_nn_signal": 0.0,
        "paper_lasso_signal": 0.0,
    }


def test_paper_signals_can_flip_direction() -> None:
    de = DecisionEngine(
        threshold_arms=[(0.5, -1.0)],
        c_u=2.0,
        c_d=1.5,
        clip_min_pct=0.003,
        clip_max_pct=0.02,
        w_flow=0.0,
        w_mp=0.0,
        w_paper_micro=1.0,
        w_paper_nn=1.0,
        w_paper_lasso=1.0,
    )
    feats = _base_features()
    feats["paper_micro_signal"] = -1.0
    feats["paper_nn_signal"] = -1.0
    feats["paper_lasso_signal"] = -1.0

    d = de.evaluate(
        ts_ms=1_000,
        features=feats,
        p60=0.52,
        p300=0.52,
        p_final=0.52,
        rv300=0.002,
    )
    assert d.direction == -1
    assert d.reason_detail["direction_label"] == "short"
    assert "top_driver" in d.reason_detail
    assert isinstance(d.reason_detail["components"], dict)


def test_paper_consensus_gate_blocks_when_no_agreement() -> None:
    de = DecisionEngine(
        threshold_arms=[(0.5, -1.0)],
        c_u=2.0,
        c_d=1.5,
        clip_min_pct=0.003,
        clip_max_pct=0.02,
        paper_consensus_min=2,
    )
    feats = _base_features()
    feats["paper_micro_signal"] = 1.0
    feats["paper_nn_signal"] = 0.0
    feats["paper_lasso_signal"] = 0.0

    d = de.evaluate(
        ts_ms=1_000,
        features=feats,
        p60=0.56,
        p300=0.56,
        p_final=0.56,
        rv300=0.002,
    )
    assert d.can_trade is False
    assert d.reason == "paper_no_consensus"
    assert d.reason_detail["paper_agreement"] == 1.0
