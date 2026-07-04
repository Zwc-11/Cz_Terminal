# Cz Terminal

Bloomberg-like trading and research workspace for systematic backtesting, execution-linked journaling, and market microstructure analysis. Built to be fast, reproducible, and open-source friendly on Windows and Linux.

## Key Features
- Strategy editor with comment-based parameter detection (`# @param`) used to drive optimization sweeps
- Heatmap-first optimization over the built-in **MA-crossover template** (arbitrary user-strategy sweeps are on the roadmap, not yet wired)
- Event-driven market replay engine with L2 snapshot refresh and trade-by-trade playback
- Trading memory architecture for exchange event capture, trade reconstruction, journaling, and review
- Realtime risk controls in replay: pre-trade limits, dynamic reduce-only/cancel-only modes, kill switch
- Deterministic backtests with configurable seed and stable caching across runs
- Typed frontend API client + versioned backend responses
- Small, GitHub-friendly sample dataset with guidance for large local datasets
- No proprietary keys required; runs entirely on local data

## Interface Mockups
The images below are design mockups (hand-drawn SVG), not live product screenshots. Real captures and a short demo recording are tracked on the roadmap.

![Terminal Overview (mockup)](docs/screenshots/terminal-overview.svg)
![Optimization Heatmap (mockup)](docs/screenshots/heatmap.svg)

## Quickstart
Open two terminals from the repo root.

Terminal A — backend (PowerShell on Windows):
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -U pip
python -m pip install -e backend\py[dev]
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000
```

Terminal A — backend (bash on Linux/macOS):
```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e backend/py[dev]
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000
```

Terminal B — frontend:
```bash
cd frontend && npm install && npm run dev
```

Then open http://127.0.0.1:5173.

## Requirements
- Python 3.11+ (3.12 recommended)
- Node 18+
- Windows or Linux

## Data Format
Raw data is expected as CSV (or converted to Parquet) with the following normalized schema:

Trades/AggTrades:
- ts (int64, epoch ms)
- price (float64)
- qty (float64)
- side (int8, +1 buy / -1 sell)

Book depth snapshots:
- ts (int64, epoch ms)
- bid_px_1..N, bid_qty_1..N
- ask_px_1..N, ask_qty_1..N

For large datasets, point `data_root` in `shared/config/config.yaml` to a local data directory. A small sample dataset lives in `data/sample` for CI and quick demos.
Market replay uses `trades`/`aggTrades` + `bookDepth` snapshots from local data only.

## Strategy Writing
Optimization sweeps are driven by `# @param` annotations, which are parsed statically (the parameter parser never executes your code). Note that the **replay engine does execute strategy code** (`load_python_strategy` runs the strategy source), so treat strategy files as trusted local code.

Example:
```text
# @param atr_period int default=14 sweep=10,14,20
# @param lookback int default=20 sweep=10,20,30,40
# @param atr_mult float default=2.0 sweep=1.0,1.5,2.0,2.5
# @param use_ema bool default=false sweep=true,false
```

Supported sweeps:
- `sweep=1,2,3`
- `sweep=range(10,51,5)`
- `sweep=linspace(0.5,2.0,7)`

More guidance: `docs/strategies.md`.

## Optimization
- The optimizer currently sweeps the built-in **MA-crossover template** (`fast_period`, `slow_period`, `use_ema`, `allow_short`), regardless of the strategy open in the editor. Arbitrary-strategy sweeps are on the roadmap.
- Heatmap is the default view and computed first
- 3D surface is optional and computed only on demand
- Results stream in batches to avoid UI freezes and RAM spikes

Details: `docs/optimization.md`.

## Reproducibility
- Deterministic seed in `shared/config/config.yaml`
- Versioned API responses + consistent parameter schema parsing
- Cache paths are stable and data-root relative

## Performance Notes
- Optimization results stream in batches to avoid UI stalls
- Heatmap is the default view; 3D is computed on demand
- Indicators and cached bars are reused across runs when possible
- Result tables are virtualized for large grids

## Documentation
- `docs/architecture.md` - component diagram and data flow
- `docs/trading_memory_architecture.md` - execution-linked journal and personalized review architecture
- `docs/PROJECT_STRUCTURE.md` - canonical folder ownership and layout
- `docs/REALTIME_RISK_ENGINE.md` - pre/in/post-trade risk controls and API wiring
- `docs/ENGINEERING_STANDARDS.md` - production engineering checklist
- `docs/backtesting-model.md` - fills, slippage, and fees assumptions
- `docs/market-replay.md` - event loop, merge rules, time semantics
- `docs/execution-model.md` - replay fill policies and queue approximation
- `docs/data.md` - data layout, ZIP handling, import steps
- `docs/performance.md` - batching, downsampling, memory strategy
- `docs/validation.md` - realism caveats and limitations
- `docs/optimization.md` - streaming/parallel sweep design
- `docs/api.md` - endpoints + payload examples
- `docs/strategies.md` - strategy writing guide + templates
- `docs/benchmarks.md` - performance methodology
- `docs/contributing.md` - style guide and contribution flow

## Repository Health
Run a quick structural health check:
```bash
python tools/dev/repo_health_check.py
```

## Roadmap
- Arbitrary user-strategy optimization sweeps (today: MA-crossover template only)
- Add more strategy templates (momentum, mean reversion, volatility breakout)
- Extend execution model (funding accrual, liquidation, participation-capped fills)
- Expand benchmark suite and publish baseline results

## Contributing
See `docs/contributing.md`.

## License
MIT (see `LICENSE`).
