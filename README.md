# Cz Terminal

Bloomberg-like trading and research workspace for systematic backtesting, execution-linked journaling, and market microstructure analysis. Built to be fast, reproducible, and open-source friendly on Windows and Linux.

## Key Features
- Strategy editor with safe, comment-based parameter detection (`# @param`) for optimization sweeps
- Heatmap-first optimization with streamed progress, chunking, and bounded concurrency
- Event-driven market replay engine with L2 snapshot refresh and trade-by-trade playback
- Trading memory architecture for exchange event capture, trade reconstruction, journaling, and review
- Realtime risk controls in replay: pre-trade limits, dynamic reduce-only/cancel-only modes, kill switch
- Deterministic backtests with configurable seed and stable caching across runs
- Typed frontend API client + versioned backend responses
- Small, GitHub-friendly sample dataset with guidance for large local datasets
- No proprietary keys required; runs entirely on local data

## Screenshots
![Terminal Overview](docs/screenshots/terminal-overview.svg)
![Optimization Heatmap](docs/screenshots/heatmap.svg)

## Quickstart (3 commands)
Open two terminals from the repo root.

Terminal A (backend, PowerShell):
```powershell
# 1) make sure you're in the repo root
cd E:\Cz_Terminal

# 2) delete the broken venv
Remove-Item -Recurse -Force .venv -ErrorAction SilentlyContinue

# 3) create venv with Windows Python 3.11
py -3.11 -m venv .venv

# 4) activate it
.\.venv\Scripts\Activate.ps1

# 5) upgrade installer tools + install backend deps
python -m pip install -U pip setuptools wheel
python -m pip install -e backend\py[dev]

# 6) verify pydantic_core loads
python -c "import pydantic_core; print('pydantic_core OK')"

# 7) run backend
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000


Terminal A (backend, bash):
```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e backend/py[dev]
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000
```

Terminal B (frontend):
```bash
cd frontend && npm install && npm run dev
```

Open http://127.0.0.1:5173

If you are already in `backend/`, install with:
```powershell
python -m pip install -e .\py[dev]
```

## Requirements
- Python 3.11+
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
The optimizer only reads `# @param` annotations. It never executes or introspects code.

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
- Add more strategy templates (momentum, mean reversion, volatility breakout)
- Extend execution model (order book simulation stubs, partial fills)
- Expand benchmark suite and publish baseline results

## Contributing
See `docs/contributing.md`.

## License
MIT (see `LICENSE`).
