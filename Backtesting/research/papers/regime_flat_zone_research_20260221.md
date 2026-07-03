# 5m Flat-Zone Diagnosis and Research Notes (2026-02-21)

## Problem
- User-observed issue: 1m/3m/5m entries look similar, and 5m has long flat segments (win/loss churn, near break-even).
- Internal diagnosis (from current runner):
  - Strong shared directional controls (`_global_directional_gates`, shock cooldown, macro bias routing) can synchronize sides.
  - Low-TF configuration heavily biases trend-following and side asymmetry, reducing diversification across timeframes.
  - During low-edge/noisy periods, event-driven replay shows churn with weak directional edge.

## Paper-backed ideas used
- Explainable microstructure stability and adverse-selection behavior:
  - https://arxiv.org/abs/2602.00776
- NN strategy with feature extraction + labeling + stop-loss logic:
  - https://link.springer.com/article/10.1007/s00500-025-10980-7
- Lasso-type anomaly factor selection (MKT, MOM2, RMOM):
  - https://www.sciencedirect.com/science/article/abs/pii/S0275531926000255
- Regime-switch forecasting and out-of-sample caution:
  - https://link.springer.com/article/10.1007/s42521-024-00123-2
- Dynamic grid adaptation in range regimes:
  - https://arxiv.org/abs/2506.11921
- RF intraday predictability evidence (Portuguese, USP):
  - https://doi.org/10.11606/D.12.2023.tde-04092023-191410
- Causal crypto forecasting (Japanese, J-STAGE):
  - https://doi.org/10.11517/jsaisigtwo.2025.BI-027_16
- Trend-timing behavior in crypto (Chinese):
  - https://doi.org/10.12341/jssms22863
- RSI/SMA + ML entry logic (Turkish):
  - https://doi.org/10.16953/deusosbil.1644348
- RU ML/MA strategy reference:
  - https://doi.org/10.33693/2313-223X-2024-11-2-11-21

## Implemented experimental math layer
- Added `paper_entropy_regime_blend` entry method in:
  - `Backtesting/runners/run_quality_trade_full_dataset.py`
- Core idea:
  - Range regime: mean-reversion edge from `bb_z`, `rsi14`, `ret_1`, `mom_3`.
  - Trend regime: continuation edge from `ret_regime`, `trend_long`, `trend_strength`, flow.
  - ADX/CHOP + volatility/jump constraints route between range and trend entry logic.

## No-cheat run evidence (event-driven replay)
- Run: `Backtesting/results/quality_improve_regimeblend_20260221_btc_5m_fast/summary.json`
- Run: `Backtesting/results/quality_improve_regimeblend_v2_20260221_btc_5m_fast/summary.json`
- Result:
  - Both experiments degraded OOS Sharpe/return versus baseline.
  - Main failure mode: too many fallback days in walkforward (`fitted_days` low, `fallback_days` high), causing poor side behavior.

## Focused window retest (no-cheat, event-driven)
- Added optional range controls to runner:
  - `--start-day`
  - `--end-day`
- Window tested: `2025-12-10 -> 2026-01-10` (5m, BTCUSDT, walkforward core fast)
- Run with day-floor:
  - `Backtesting/results/quality_patchcheck_5m_20251210_20260110/summary.json`
  - Micro Sharpe: `-1.78`, NN Sharpe: `0.52`
- Run without day-floor:
  - `Backtesting/results/quality_patchcheck_5m_20251210_20260110_nofloor/summary.json`
  - Micro Sharpe: `5.05`, NN Sharpe: `4.72`
- Interpretation:
  - In this window, forcing `min_day_trades=11` increased fallback pressure and hurt OOS quality.
  - Relaxing floor allowed higher-quality parameter fits and improved Sharpe and profit factor materially.

## Baseline attribution (what currently works better)
- Baseline 5m run:
  - `Backtesting/results/quality_notional_compare_20260220_btc_5m/summary.json`
- Trade-regime attribution shows positive PnL is still dominated by trend regimes; range contributes but smaller.
- Worst 10-day drawdown window clusters around post-spike transition (roughly late Nov to early Dec), consistent with regime instability/churn.

## Practical takeaway
- The new regime-blend formula is plausible but currently over-selects low-quality states in walkforward under day-trade constraints.
- Next iteration should keep baseline core, then add:
  - smaller controlled regime overlay,
  - stricter fallback penalty in optimizer objective,
  - explicit anti-synchronization constraints across TFs.
