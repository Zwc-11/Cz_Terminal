# Paper Strategy Backtests (1m/5m)

This folder contains three research-inspired strategy implementations wired into the existing `bmxbt` trade-by-trade replay engine.

No strategy here can see the future: see "No future" in `docs/backtesting-model.md` for the rules,
and for the older results that broke them. The proof runs with
`python -m pytest Backtesting/tests`.

## Layout
- `runners/`: executable backtest runners
- `analysis/`: plotting and analysis scripts
- `strategies/`: per-paper signal implementations
- `research/papers/`: paper notes and references
- `common/`: shared replay adapters and strategy harness
- `quality_full_dataset/`: internal core package for the quality-filtered full-dataset runner
- `results/`: generated run outputs

Legacy top-level entrypoints (`Backtesting/run_*.py`, `Backtesting/plot_*.py`) are kept as compatibility shims.

## Strategies
- `strategies/explainable_microstructure/` (arXiv `2602.00776`)
- `strategies/nn_trading/` (Springer `10.1007/s00500-025-10980-7`)
- `strategies/lasso_factor/` (RIBAF `10.1016/j.ribaf.2026.103298`)
- `strategies/jump_style_alpha/` (internal jump-style executable-edge research strategy)

## Run all three (auto-tuned)
From repository root:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_paper_strategies.py
```

This runner searches windows and settings until each strategy has a positive Sharpe ratio, so its
numbers are the best of many tries on the same data. Do not read them as a forecast.

Outputs:
- `Backtesting/results/latest_summary.json`
- `Backtesting/results/latest_summary.md`
- timestamped run folder under `Backtesting/results/`

Note:
- The default runner uses focused BTCUSDT windows and 1m/5m bar execution to keep trade-by-trade runtime tractable.
- Runner objective is positive Sharpe per strategy on selected windows; if model candidates fail, it can use a trend fallback policy in that strategy slot.

## Run quality-filtered full-dataset replay (loss analysis + plots)
From repository root:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py
```

Run with realistic Binance USD-M taker assumptions (fees + low slippage for liquid perps + depth fill):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --execution-profile binance_um_vip0_taker --symbol BTCUSDT
```

Use BNB-discount futures fee profile:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --execution-profile binance_um_vip0_taker_bnb --symbol ETHUSDT
```

Less-overfit walk-forward mode (train on prior days, trade next day):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --lookback-days 21 --min-train-days 10
```

Run on a different timeframe (for example `5m` or `15m`):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --bar-interval 5m
```

Run the jump-style alpha full-dataset matrix on BTC and ETH across `1m`, `5m`, and `15m`:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_jump_style_alpha_full_dataset.py --symbols BTCUSDT ETHUSDT --bar-intervals 1m 5m 15m
```

Enable causal warmup trading from dataset start (fit first N bars each warmup day, trade remaining bars):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --warmup-bootstrap-bars 240
```

Use full paper-entry search (slower):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --entry-method-scope all
```

Constrained parameter search with strict daily trade floor (example: >10/day target):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --entry-method-scope all --param-search-level standard --min-day-trades 22 --min-day-trade-coverage 1.0
```

Profit-first optimization target (still walk-forward, out-of-sample by day):

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --entry-method-scope all --param-search-level standard --optimize-target profit --min-day-trades 22 --min-day-trade-coverage 1.0
```

Override stop-loss for a specific strategy:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --validation-mode walkforward --strategies nn_trading_1007_s00500_025_10980_7 --stop-loss-override nn_trading_1007_s00500_025_10980_7=0.015
```

Paper-entry optimization is enabled for `micro` and `nn` in this runner:
- each walk-forward day can tune `entry_method + long/short threshold asymmetry + hold`.
- methods are cataloged in `Backtesting/quality_full_dataset/shared.py` and re-exported by `Backtesting/runners/run_quality_trade_full_dataset.py` as `PAPER_ENTRY_METHOD_LIBRARY`.
- tuning remains out-of-sample by day (train on prior days, execute next day).
- `nn` scoring includes additional statistical regime features (`trend_tstat`, `vol_ratio_15_90`, `ret_regime`) and optimizer risk terms (Sortino/Calmar/tail risk/skew).

Resume an interrupted run:

```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting/runners/run_quality_trade_full_dataset.py --run-dir E:\Cz_Terminal\Backtesting\results\<run_folder> --skip-existing
```

Outputs:
- `Backtesting/results/latest_quality_trade_summary.json`
- `Backtesting/results/latest_quality_trade_summary.md`
- per-strategy loss files: `*_loss_analysis.json`, `*_loss_trades.json`
- plots:
  - `Backtesting/results/plots/quality_full_dataset_equity_all3.png`
  - `Backtesting/results/plots/quality_full_dataset_entries_all3.png`

## Make Targets
From `Backtesting/`:

```powershell
make paper
make paper-full
make paper-quality
make plot-full-graphs
make fmt-check
make smoke
```

Or run directly:
```powershell
E:\Cz_Terminal\.venv\Scripts\python.exe Backtesting\analysis\plot_full_dataset_trade_graphs.py --summary Backtesting\results\latest_full_dataset_summary.json --output-dir Backtesting\results\plots
```

## Folder Hygiene
- `results/` is kept in git only as a folder holder (`.gitignore`), run outputs are ignored.
- Strategy `artifacts/` folders are also ignored by default.
