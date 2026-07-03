# Project Structure

This repository is a multi-domain trading workspace. Use these folders as the canonical layout:

## Top-Level Modules
- `apps/`
  - Application wrappers and entrypoint notes for terminal/Desktop shells.
- `backend/`
  - Core replay engine, API, ingestion, trading-memory services, metrics, and tests.
  - Includes realtime risk module: `backend/py/src/bmxbt/risk/`.
  - Includes trading-memory module: `backend/py/src/bmxbt/trading_memory/`.
  - HTTP/API implementation now lives under `backend/py/src/bmxbt/http/` with:
  - `contracts.py` for request/response models
  - `routers/` for FastAPI route groups
  - `runtime.py` for shared API state/helpers
- `engine_cpp/`
  - C++20 replay engine and trading-memory core for live/event-driven workflows.
- `frontend/`
  - UI application (strategy editor, terminal workspace, dashboards).
- `Backtesting/`
  - Research strategy implementations and replay runners.
  - Normalized sublayout:
  - `Backtesting/runners/`
  - `Backtesting/analysis/`
  - `Backtesting/strategies/`
  - `Backtesting/research/papers/`
  - `Backtesting/common/`
  - `Backtesting/results/`
  - `Backtesting/quality_full_dataset/`
    - Internal core package behind `runners/run_quality_trade_full_dataset.py`
    - Split into `shared.py`, `features.py`, `entry_methods.py`, `scoring.py`,
      `quality_search.py`, `positioning.py`, `walkforward.py`, `execution.py`,
      `reporting.py`, and `pipeline.py`
- `MLtraining/`
  - Online/paper ML strategy engines and training/runtime logs.
- `tools/`
  - Utility scripts, operational tooling, and local dashboards.
- `shared/`
  - Shared configuration and cross-module assets.
- `sql/`
  - SQLite schema and analytical views for local-first stateful modules.
- `docs/`
  - Architecture, API contracts, and engineering practices.

## Source vs Generated Data
- Source code and docs should be tracked in git.
- Generated outputs should not be tracked:
  - `Backtesting/results/`
  - `Backtesting/*/artifacts/`
  - `MLtraining/**/runs/`
  - `data/state/*.db`
  - `catboost_info/`
  - `__pycache__/`, `.pytest_cache/`, `.venv/`

Each generated-output directory includes a `.gitignore` to keep the folder while ignoring run artifacts.

## Folder Ownership
- `backend/py/src/bmxbt/**`: engine/API core
- `backend/py/src/bmxbt/trading_memory/**`: exchange sync, journal storage, trade memory services
- `engine_cpp/include/bmxbt/trading_memory/**` and `engine_cpp/src/trading_memory/**`: C++ trading-memory core
- `Backtesting/**`: strategy research and experiment replay
- `MLtraining/ms_sop21_logit_binance/**`: online model + live paper loop
- `frontend/src/**`: UI code

Changes should stay in the owning module unless shared interfaces require coordinated updates.

## Naming Conventions
- Python modules: `snake_case`
- Classes: `PascalCase`
- Constants: `UPPER_SNAKE_CASE`
- Strategy folders: `Backtesting/strategies/<strategy_name>`
- Runtime output folders: timestamp suffix (`*_YYYYMMDD_HHMMSS`)

## Run Entry Points
- Backend API: `python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000`
- Trading memory DB init: `python -m bmxbt.cli trading-memory-init`
- Backtesting sweep: `python Backtesting/runners/run_paper_strategies.py`
- Full-dataset backtesting: `python Backtesting/runners/run_paper_strategies_full_dataset.py`
- Quality filtered walk-forward: `python Backtesting/runners/run_quality_trade_full_dataset.py`
  - Implementation package: `Backtesting/quality_full_dataset/`
- Trade graphs: `python Backtesting/analysis/plot_full_dataset_trade_graphs.py`
- ML paper loop: `python -m ms_sop21.main ...` from `MLtraining/ms_sop21_logit_binance`
- Repo health: `python tools/dev/repo_health_check.py`
