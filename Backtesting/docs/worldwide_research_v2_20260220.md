# Worldwide Research Pack (2026-02-20) and V2 Implementation Notes

Scope: Build copy-safe strategy variants (`*_research_v2`) without modifying baseline strategy names.

## Papers and Sources (Worldwide)

1. Explainable Patterns in Cryptocurrency Microstructure (arXiv, 2026)
- Link: https://arxiv.org/abs/2602.00776
- Use in code: microstructure regime-aware filtering and execution gating design basis.

2. Trading strategy for Bitcoin and Ethereum by neural network model (Soft Computing, 2026)
- Link: https://link.springer.com/article/10.1007/s00500-025-10980-7
- Use in code: NN regime-confidence style gating and walk-forward design baseline.

3. Taming crypto anomalies: A Lasso-type factor model (RIBAF, 2026)
- Link: https://www.sciencedirect.com/science/article/abs/pii/S0275531926000255
- Use in code: sparse-factor robustness logic used in existing factor branch and portfolio filters.

4. Bitcoin wild moves: order flow toxicity and price jumps (RIBAF, 2025)
- Link: https://www.sciencedirect.com/science/article/pii/S0275531925002900
- DOI: 10.1016/j.ribaf.2025.102908
- Use in code: toxicity/jump controls in entry methods and risk overlays.

5. Bitcoin price prediction with RSI and SMA (Turkey, 2025)
- Link: https://doi.org/10.16953/deusosbil.1644348
- Use in code: RSI/SMA reversal and confirmation gates in entry method library.

6. Causal information and BTC returns (Japan, 2025)
- Link: https://doi.org/10.11517/jsaisigtwo.2025.BI-027_16
- Use in code: causal impulse gate and short-horizon confirmation filters.

7. BTC trend timing and swing trading (China, 2023)
- Link: https://jssmspub.com/index.php/jssm/article/view/663
- DOI: 10.12341/jssms22863
- Use in code: swing trend timing rules and persistence gating.

8. Development of ML strategy for cryptocurrency market (Russia, 2024)
- Link: https://journals.rcsi.science/2313-223X/article/view/292718
- DOI: 10.33693/2313-223X-2024-11-2-11-21
- Use in code: MA/ML hybrid directional voting (`paper_ru_ml_ma`).

9. Current trend on machine learning cryptocurrency research (Korea-linked review context)
- Link: https://www.mdpi.com/1424-8220/24/7/2107
- Use in code: model-risk emphasis and out-of-sample validation discipline.

10. Intraday Bitcoin direction with random forest (Brazil/Portuguese, 2023)
- Link: https://repositorio.usp.br/item/003178960
- DOI: 10.11606/D.12.2023.tde-04092023-191410
- Use in code: intraday direction voting gate and walk-forward validation preference.

11. Dynamic Grid Trading Strategy (arXiv, 2025)
- Link: https://arxiv.org/abs/2506.11921
- Use in code: range-regime entry option (`paper_dynamic_grid`).

12. AdaptiveTrend (Cambridge, 2026)
- Link: https://www.cambridge.org/core/journals/financial-history-review/article/adaptivetrend-a-multimarket-trendfollowing-trading-strategy/5D2B7E60CA6B6F0CC79BAA8550FCE03F
- Use in code: adaptive trend-following entry profile (`paper_adaptive_trend_follow`).

## What was implemented

- File changed: `Backtesting/runners/run_quality_trade_full_dataset.py`
- Added copy-safe strategy IDs behind a flag:
  - `explainable_microstructure_research_v2`
  - `nn_trading_research_v2`
  - Enabled by CLI: `--enable-research-copies`
- Baseline strategy IDs unchanged:
  - `explainable_microstructure_2602_00776`
  - `nn_trading_1007_s00500_025_10980_7`
- Added v2 score-kind routing and family support for:
  - entry method sets
  - risk overlays
  - walk-forward optimizer plumbing
  - macro post-filter parity (`micro_v2/nn_v2` now use same macro post-filter path as baseline family)
- Added summary metadata:
  - `enable_research_copies`

## Important finding from experiments

- Pure formula changes in early v2 trials degraded performance.
- The best v2 run for "more money" came from capital-allocation change (higher fixed-notional) while keeping signal engine parity, which improved total return but reduced risk-adjusted quality (Sharpe/PF) and increased drawdown.
