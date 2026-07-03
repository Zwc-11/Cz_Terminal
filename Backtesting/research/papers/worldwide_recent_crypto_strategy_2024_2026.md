# Worldwide Crypto Strategy Research (2024-2026)

## Scope
- Time filter: published from February 2024 onward.
- Geography/language diversity: English + Japanese + Turkish + Russian + Korean-affiliated venues.
- Objective: extract directly implementable entry/risk logic for event-driven walkforward backtesting.

## Papers and extracted trading logic
1. Explainable Patterns in Cryptocurrency Microstructure (arXiv, 2026-01-31)  
   Link: https://arxiv.org/abs/2602.00776  
   Extraction: use regime gating + interpretable microstructure factors; avoid unstable liquidity states.

2. Trading strategy for Bitcoin and Ethereum by neural network model (Soft Computing, 2026-01-21)  
   Link: https://link.springer.com/article/10.1007/s00500-025-10980-7  
   Extraction: supervised directional model + explicit trade rules + stop-loss discipline.

3. Taming crypto anomalies: A Lasso-type factor model (RIBAF, 2026 issue)  
   Link: https://www.sciencedirect.com/science/article/abs/pii/S0275531926000255  
   Extraction: sparse factor selection (MKT/MOM/RMOM style) and turnover-aware factor exposure.

4. Dynamic Spot and Futures Trading Strategies for Cryptocurrency with a Korelative Venue Share Indicator (Systems, 2026)  
   Link: https://www.mdpi.com/2079-8954/14/2/110  
   Extraction: venue-share/flow-state aware dynamic allocation, volatility-adaptive switching.

5. Forecasting and Trading Under Changing Market Conditions in Digital Asset Markets (Computational Economics chapter, 2025)  
   Link: https://link.springer.com/chapter/10.1007/978-3-031-91970-0_10  
   Extraction: switch models by regime; up/down predictors can differ by market condition.

6. Design of a cryptocurrency strategy with DDQN-LSTM-XGBoost (A/SOC, 2025)  
   Link: https://doi.org/10.1007/s40747-025-01977-x  
   Extraction: ensemble gating (sequence + tree + RL) with risk-aware policy selection.

7. Deep Learning and NLP Integrative Strategy for Cryptocurrency Trading (Forecasting, 2025)  
   Link: https://www.mdpi.com/2571-9394/7/3/42  
   Extraction: local-extrema alpha and sentiment/factor blending to improve short-horizon entry timing.

8. Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance (arXiv, 2025)  
   Link: https://arxiv.org/abs/2506.11921  
   Extraction: range-regime grid logic; disable in strong trend to reduce adverse selection.

9. Causal inference and crypto movement prediction (Japanese, JSAI SIG, 2025)  
   Link: https://doi.org/10.11517/jsaisigtwo.2025.BI-027_16  
   Extraction: causal consistency checks before entry (lag direction agreement).

10. Bitcoin price prediction and strategy using machine-learning methods (Turkish, DEUSOSBIL, 2025)  
    Link: https://doi.org/10.16953/deusosbil.1644348  
    Extraction: RSI/SMA + ML voting improves directional precision over naive single-signal rules.

11. Strategy based on moving averages and ML classification for crypto investing (Russian, 2024)  
    Link: https://doi.org/10.33693/2313-223X-2024-11-2-11-21  
    Extraction: MA trend filters plus classifier confirmation reduce false entries.

12. FRL with multi-head attention for ETH trend and signal extraction (arXiv, 2024)  
    Link: https://arxiv.org/abs/2408.14710  
    Extraction: state-aware policy adaptation under changing volatility clusters.

## Mapping into the codebase
- New entry block: `paper_global_diversity_combo_2024_2026`
- File: `Backtesting/runners/run_quality_trade_full_dataset.py`
- Core blend:
  - Trend votes: momentum + trend + EMA sign + RSI/Bollinger sanity.
  - Causal filter: sign agreement among short-lag returns and regime drift.
  - Range filter: local-extrema mean reversion under calm volatility/jump limits.
  - Strong-regime guard: avoid counter-side trades under persistent high-ADX trend.

## Verification principle
- No-cheat evaluation: walkforward only, day-by-day out-of-sample replay, event-driven fills.

## Run outputs tied to this research pass
- Exhaustive profit (lookback 21):  
  `Backtesting/results/quality_global_diversity_combo_5m_20251210_20260110/summary.json`
- Exhaustive profit (lookback 7):  
  `Backtesting/results/quality_global_diversity_combo_5m_20251210_20260110_l7/summary.json`
- Cross-run comparison artifact:  
  `Backtesting/results/quality_global_diversity_combo_5m_20251210_20260110/comparison_vs_baselines.json`
