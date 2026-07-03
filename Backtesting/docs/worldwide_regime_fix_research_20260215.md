# Worldwide Research Pack (10 Papers) + Implementation Mapping

Date: 2026-02-15
Scope: Fix post-regime-flip losses after 2025-11-22 in `explainable_microstructure_2602_00776` and `nn_trading_1007_s00500_025_10980_7`.

## 1) Explainable Patterns in Cryptocurrency Microstructure (arXiv, 2026)
- Link: https://arxiv.org/abs/2602.00776
- Region/Language: Global, English
- Extracted idea: microstructure/flow features are regime-dependent; adverse-selection risk spikes during stress.
- Strategy integration: stronger microstructure stress filters + shock cooldown + macro-bias overlay.

## 2) Trading strategy for Bitcoin and Ethereum by neural network model (Soft Computing, 2026)
- Link: https://link.springer.com/article/10.1007/s00500-025-10980-7
- Region/Language: Europe, English
- Extracted idea: regime-aware gating improves directional accuracy.
- Strategy integration: trend-consistency gates + confidence-based scaling + regime-aware entry filtering.

## 3) Taming crypto anomalies: A Lasso-type factor model (RIBAF, 2026)
- Link: https://www.sciencedirect.com/science/article/abs/pii/S0275531926000255
- Region/Language: Global, English
- Extracted idea: factor strength is unstable across regimes; shrinkage reduces tail risk.
- Strategy integration: reduced optimizer bias to force side balance; higher weight on trend alignment.

## 4) Regime switching forecasting for cryptocurrencies (Digital Finance, 2022)
- Link: https://link.springer.com/article/10.1007/s42521-021-00046-8
- Region/Language: Global, English
- Extracted idea: regime-switching models improve performance vs static models.
- Strategy integration: faster walk-forward adaptation + protective state earlier in drawdowns.

## 5) Previsibilidade da direção do preço intradiário do bitcoin... random forest (USP, 2023)
- Link: https://www.teses.usp.br/teses/disponiveis/12/12139/tde-04092023-191410/?lang=en
- Region/Language: Brazil, Portuguese
- Extracted idea: intraday direction predictors require robust walk-forward validation.
- Strategy integration: walk-forward tuning + macro-bias override when edge is weak.

## 6) BITCOIN FİYAT HAREKETLERİNİN TAHMİNİ... RSI ve SMA... (DEÜ, 2025)
- Link: https://dergipark.org.tr/en/pub/deusosbil/issue/91423/1644348
- Region/Language: Turkey, Turkish/English metadata
- Extracted idea: RSI/SMA + ML filter reduces false entries.
- Strategy integration: strict anti-chase filters in entry shields.

## 7) Artificial intelligence to detect price surges in crypto networks (RIETI DP 25-E-113, 2025)
- Link: https://www.kyoto-u.ac.jp/en/research-news/2025-06-26-0
- Region/Language: Japan, Japanese/English
- Extracted idea: abnormal network states precede sharp moves; early risk control is crucial.
- Strategy integration: early protect/lock triggers + shock-guard overlays.

## 8) Informed trading in Bitcoin: VPIN and volatility (J. Risk Financial Management, 2021)
- Link: https://www.mdpi.com/1911-8074/14/2/86
- Region/Language: Global, English
- Extracted idea: order-flow toxicity helps identify adverse-selection regimes.
- Strategy integration: toxicity/jump proxy filters and cooldown gating.

## 9) Order flow image for predicting financial market volatility (arXiv, 2023)
- Link: https://arxiv.org/abs/2304.02472
- Region/Language: Global, English
- Extracted idea: order-flow structure can predict volatility regimes.
- Strategy integration: volatility-aware gating and protective overlays.

## 10) LSTM based portfolio management in cryptocurrency market (AIMS Mathematics, 2021)
- Link: https://www.aimspress.com/article/doi/10.3934/math.2021164
- Region/Language: China/Global, English
- Extracted idea: regime-aware allocation improves robustness vs naive exposure.
- Strategy integration: macro-bias day override for trend persistence regimes.

## Code Changes Applied
- File: `Backtesting/runners/run_quality_trade_full_dataset.py`
- Added feature diagnostics:
  - `atr14`, `adx14`, `chop14`, `trend_persistence_32`, `trend_persistence_96`
- Improved directional gating:
  - stronger hysteresis in `_global_directional_gates`
- Added shock-control logic:
  - `_apply_shock_cooldown_to_signals`
- Strengthened entry quality shields:
  - anti-chase and pullback constraints in `_entry_quality_shields`
- Reduced forced low-quality trades:
  - narrower threshold relaxation + risk-mode floor relaxation in `_enforce_day_trade_floor`
- Improved regime risk control:
  - earlier `protect/lock` triggers in walk-forward daily state machine
- Reduced optimizer side-balance bias:
  - objective reweighting in `_optimize_quality_positions`
- Improved directional share adaptation:
  - stronger bearish/bullish target-long-share skew in `_adaptive_target_long_shares`

## Why This Targets the 2025-11-22 Problem
- Your failure was a regime-transition execution problem: entries remained active during noisy/shock windows and quality degraded.
- The patch focuses on:
  1) rejecting late-chase entries,
  2) adding shock cooldown,
  3) switching risk mode earlier,
  4) avoiding forced floor trades in protective states.
