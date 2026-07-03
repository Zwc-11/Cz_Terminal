# Quality Full Dataset Core

This package contains the internal implementation behind
`Backtesting/runners/run_quality_trade_full_dataset.py`.

## Module Layout
- `shared.py`: repo path bootstrapping, constants, dataclasses, CLI/execution settings
- `features.py`: feature engineering and entry-context construction
- `entry_methods.py`: paper-entry method defaults and catalog logic
- `scoring.py`: score generation for microstructure, NN-style, and lasso variants
- `quality_search.py`: threshold/hold/risk-overlay search helpers
- `positioning.py`: entry shields, adverse exits, and position construction
- `walkforward.py`: daily walk-forward optimization and day-level tuning
- `execution.py`: day-by-day replay execution helpers
- `reporting.py`: loss analysis, summaries, and plotting/report helpers
- `pipeline.py`: top-level CLI orchestration

## Public Entry Point
- Stable CLI: `python Backtesting/runners/run_quality_trade_full_dataset.py`

Keep the runner wrapper thin and place implementation changes in this package.
