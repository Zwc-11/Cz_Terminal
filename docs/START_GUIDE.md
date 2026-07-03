# Quick Start Guide

## Run Backend + Frontend (Windows)
Open two PowerShell terminals.

One-command launcher:
```powershell
cd E:\Cz_Terminal
powershell -ExecutionPolicy Bypass -File .\tools\dev\windows\START_DEEPCOIN_TERMINAL.ps1 -KillStale
```

Or double-click:
```text
tools\dev\windows\START_DEEPCOIN_TERMINAL.bat
```

Manual flow:

Backend:
```powershell
cd E:\Cz_Terminal
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e backend/py[dev]
$env:DATA_ROOT = "E:\Cz_Terminal\data"
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000 --app-dir E:\Cz_Terminal\backend\py\src
```

Frontend:
```powershell
cd E:\Cz_Terminal\frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Then open http://127.0.0.1:5173

If port 8000 is in use, run the backend on 8001 instead and update the frontend setting `Backend URL` to match.

## Connect Your Deepcoin Account
Deepcoin credentials stay on the backend. Add them to your shell or `.env` before starting `uvicorn`:

```powershell
$env:DEEPCOIN_API_KEY = "..."
$env:DEEPCOIN_SECRET_KEY = "..."
$env:DEEPCOIN_PASSPHRASE = "..."
$env:DEEPCOIN_UID = "9338843" # optional but useful for account labeling
$env:DEEPCOIN_ACCOUNT_LABEL = "primary"
$env:DEEPCOIN_INST_TYPE = "SWAP"
$env:DEEPCOIN_DEFAULT_CCY = "USDT"
```

The workspace account panel reads from `/exchange/deepcoin/account/overview`, so the browser never stores your exchange secret.

## Sample Data (Optional)
Generate a tiny sample dataset and point `DATA_ROOT` to it:
```powershell
python tools\dev\generate_sample_data.py
$env:DATA_ROOT = "E:\Cz_Terminal\data\sample"
```

## Run Backend + Frontend (macOS/Linux)
Backend:
```bash
cd /path/to/Cz_Terminal
python -m venv .venv
source .venv/bin/activate
python -m pip install -e backend/py[dev]
export DATA_ROOT="/path/to/Cz_Terminal/data"
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000 --app-dir backend/py/src
```

Optional sample data:
```bash
python tools/dev/generate_sample_data.py
export DATA_ROOT="/path/to/Cz_Terminal/data/sample"
```

Frontend:
```bash
cd frontend
npm install
npm run dev
```

## Backend (bmxbt)
From repo root:
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e backend/py[dev]
```

Configure paths in `shared/config/config.yaml`, then run:
```bash
bmxbt doctor --symbol BTCUSDT --year 2025
```

Bootstrap Binance UM data into `data/Binance_data`, then ingest and build bars:
```bash
bmxbt sync-binance-um --symbol BTCUSDT --bootstrap-start-date 2025-11-01
```

Tests:
```bash
python -m pytest backend/py/tests
```

## Strategy Params (Optimization Sweep)
Use `# @param` annotations. The optimizer reads this schema and builds the sweep UI.

```text
# @param fast_period int default=20 sweep=10,20,30
# @param use_ema bool default=false sweep=true,false
```

## Screenshots
Save manual QA screenshots under `docs/screenshots/`.
