# Backtesting Refactor Notes

## New Canonical Paths
- Runners:
  - `Backtesting/runners/run_paper_strategies.py`
  - `Backtesting/runners/run_paper_strategies_full_dataset.py`
  - `Backtesting/runners/run_quality_trade_full_dataset.py`
- Analysis:
  - `Backtesting/analysis/plot_full_dataset_trade_graphs.py`
- Strategies:
  - `Backtesting/strategies/explainable_microstructure/`
  - `Backtesting/strategies/nn_trading/`
  - `Backtesting/strategies/lasso_factor/`
- Research:
  - `Backtesting/research/papers/`

## Compatibility Shims
Legacy entrypoints are still available and forward to the new locations:
- `Backtesting/run_paper_strategies.py`
- `Backtesting/run_paper_strategies_full_dataset.py`
- `Backtesting/run_quality_trade_full_dataset.py`
- `Backtesting/plot_full_dataset_trade_graphs.py`
- `Backtesting/strategy_*/build_signals.py`

## Nested Results Migration
Historical outputs from `Backtesting/Backtesting/results/` were moved into `Backtesting/results/`.
The plotter now auto-repairs stale result paths if summaries still point to the nested folder.
