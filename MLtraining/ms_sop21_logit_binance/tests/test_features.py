from __future__ import annotations

from ms_sop21.microstructure.features import MicrostructureFeatureEngine


def test_feature_windows_and_bundle() -> None:
    fe = MicrostructureFeatureEngine(windows_s=(60, 300))

    bundle = None
    for i in range(0, 380):
        ts_ms = i * 1000
        mid = 100.0 + i * 0.01
        metrics = {
            "mid": mid,
            "micropressure": 0.00001,
            "spread_frac": 0.0002,
            "obi5": 0.1,
            "obi20": 0.05,
            "slope_ratio": 1.1,
            "depth_near": 500.0,
            "cancel_bid": 1.0,
            "cancel_ask": 1.5,
            "replenish_bid": 2.0,
            "replenish_ask": 2.2,
            "churn": 0.03,
            "vacuum_flag": 0,
        }
        fe.ingest_book(metrics=metrics, ts_ms=ts_ms)
        fe.ingest_trade(sign=1, qty=2.0, ts_ms=ts_ms)
        fe.ingest_mark(mark=mid * 1.0001, ts_ms=ts_ms)
        bundle = fe.finalize_second(
            sec_ts_ms=ts_ms,
            book_stable=True,
            latency_ok=True,
            spread_max_frac=0.001,
        )

    assert bundle is not None
    raw = bundle["raw"]
    z = bundle["z"]

    assert "cvd_60" in raw
    assert "impact_kappa_300" in raw
    assert "hawkes_imb_60" in raw
    assert "spread_ok" in raw
    assert raw["cvd_60"] > 0
    assert raw["spread_ok"] == 1.0
    assert "cvd_60" in z
