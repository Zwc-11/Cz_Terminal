from __future__ import annotations

from ms_sop21.strategy.paper_heads import PaperStrategyHeads


def test_paper_heads_output_ranges() -> None:
    heads = PaperStrategyHeads()
    feats = {
        "ofi_60": 0.3,
        "ofi_300": 0.2,
        "micropressure_60": 0.0002,
        "hawkes_imb_60": 0.15,
        "spread_60": 0.00025,
        "spread_300": 0.00028,
        "rv_300": 0.0012,
        "absorption_60": 120.0,
        "absorption_300": 90.0,
        "pers_60": 0.2,
        "pers_300": 0.1,
        "runmax_60": 5.0,
        "runmax_300": 9.0,
        "basis_60": 0.0001,
        "impact_kappa_60": 0.02,
        "obi5_60": 0.08,
        "obi20_60": 0.03,
    }
    out = heads.evaluate(feats)
    f = out.as_features()

    assert -1.0 <= out.micro_score <= 1.0
    assert -1.0 <= out.nn_score <= 1.0
    assert -1.0 <= out.lasso_score <= 1.0
    assert -1.0 <= out.ensemble_score <= 1.0
    assert 0.0 <= out.ensemble_prob_long <= 1.0
    assert f["paper_micro_signal"] in (-1.0, 0.0, 1.0)
    assert f["paper_nn_signal"] in (-1.0, 0.0, 1.0)
    assert f["paper_lasso_signal"] in (-1.0, 0.0, 1.0)
    assert f["paper_ensemble_signal"] in (-1.0, 0.0, 1.0)
