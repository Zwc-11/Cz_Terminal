# ms_sop21_logit_binance

Microstructure-first, online probabilistic paper engine for Binance USD-M futures.

## Scope

- **Paper trading only** (no API keys, no live order placement).
- Uses Binance USD-M **public** market-data streams:
  - `@aggTrade` (100ms)
  - `@depth@100ms` (diff book)
  - `@markPrice@1s`
- Reconstructs local L2 orderbook with **snapshot + diff bridging** and update-id continuity checks.
- Computes microstructure features every second (book state/dynamics, flow, impact, Hawkes, absorption).
- Uses two online logistic models (`H=60s`, `H=300s`) with streaming updates from triple-barrier labels.
- SOP state machine with gates, trigger persistence, judgment, harvest, cooldown, daily kill.

## Install

```bash
cd MLtraining/ms_sop21_logit_binance
python -m venv .venv
. .venv/Scripts/activate
pip install -r requirements.txt
```

## Run

```bash
python -m ms_sop21.main --symbol solusdt --paper --notional 2500 --panel_leverage 25
```

Optional:

```bash
python -m ms_sop21.main --symbol btcusdt --paper --notional 2500 --panel_leverage 25 --runtime_seconds 1800
```

Auto-weight paper heads from latest quality backtest summary:

```bash
python -m ms_sop21.main --symbol btcusdt --paper --backtest_summary_json ../../Backtesting/results/latest_quality_trade_summary.json
```

REST transport (public endpoints only):

```bash
python -m ms_sop21.main --symbol btcusdt --paper --transport rest --runtime_seconds 600
```

Run forever with auto-restart supervisor:

```bash
python run_forever.py --symbol btcusdt --transport ws --notional 2500 --panel_leverage 25
```

Analyze a run (orderflow + trade summary):

```bash
python analyze_run.py --run_dir latest
```

Make targets:
```bash
make test
make paper-ws
make paper-rest
make paper-forever
make analyze
```

## What gets logged

Each run writes under `runs/<symbol>_<utc_timestamp>/`:

- `events.jsonl` (WS status, drift resets, lifecycle)
- `decisions.jsonl` (per-second probabilities, EV, thresholds, gates, and `reason_detail` with long/short drivers)
- `trades.jsonl` (paper fills, pnl, entry/exit reasons, and entry rationale snapshot)
- `model_updates.jsonl` (online updates after label finalization)
- `reflections.jsonl` (top positive/negative feature contributions)
- `summary.json`

Supervisor runs are logged under `runs_supervisor/<symbol>_<utc>/` with:
- `supervisor.log`
- `supervisor_state.json`

`runs/` is intentionally ignored by git to keep commits clean.

## Feature groups (microstructure-first)

For windows `60s` and `300s`:

1. **Orderbook state**: spread, OBI(5/20), micropressure, slope ratio, near-mid depth.
2. **Orderbook dynamics**: cancel/replenish rates, vacuum flags, churn.
3. **Trade flow**: CVD, OFI proxy, trade/volume arrival rates, aggressor persistence, run max.
4. **Impact/absorption**: rolling Kyle kappa and absorption ratio.
5. **Hawkes**: buy/sell intensity and imbalance.
6. **Regime gates**: book stability, latency, spread gate.

Features are normalized online with EMA z-scores.

## Labels and online learning

- Triple barrier on mark price with horizons `60s` and `300s`.
- Barrier distances from rolling micro-vol (`RV_300`) with clipping.
- Two online FTRL logistic models (`M60`, `M300`).
- Ensemble weighting uses inverse EWMA Brier scores.
- Drift detector: fast/slow EWMA log-loss; optional reset to last good checkpoint.

## Tests

```bash
pytest -q
```

Includes tests for:

- orderbook reconstruction continuity
- rolling feature bundle generation
- online logistic update behavior
- SOP state transitions
