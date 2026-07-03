# Architecture

## Overview
Cz Terminal is a multi-runtime trading platform with five major layers:
- Frontend: React terminal UI, charts, editor, dashboards, and operator workflows
- Backend API: FastAPI service that exposes typed, versioned endpoints
- Trading Memory Services: local-first journal, exchange sync metadata, review, and analytics services
- Engine Layer: Python research/backtest engine plus C++ live/event-driven core
- Data Layer: local files, SQLite state, DuckDB analytics, and cached market datasets

## Component Diagram
```
[Frontend UI / Terminal Shell]
   |  HTTP/WS (typed client)
   v
[Backend API]
   |-- replay / optimization / market-data routes
   |-- trading-memory routes
   |
   +--> [Python Engine]
   |      +-- metrics, execution, optimization, research
   |
   +--> [Trading Memory Services]
   |      +-- exchange sync metadata
   |      +-- trade lifecycle storage
   |      +-- journal + review snapshots
   |      +-- summary and setup analytics
   |
   +--> [C++ Core]
          +-- event normalization
          +-- trade reconstruction
          +-- rules engine
          +-- live terminal hot path

[Data Layer]
   +-- local market lake / caches
   +-- SQLite trading-memory state
   +-- DuckDB analytical queries
```

## Data Flow
1) UI requests bars or runs from the backend.
2) Backend loads cached bars/footprints from `data/cache` (or builds if missing).
3) Engine executes the strategy in fast or full mode.
4) Backend streams results in batches to the UI (NDJSON) and stores run summaries.
5) UI renders heatmaps/tables and fetches full details only for selected runs.
6) Trading-memory services persist exchange facts, reconstructed trades, journal tags, and review snapshots in SQLite.
7) The C++ core owns hot-path event handling for live/exchange-linked workflows, while Python owns analytics and ML iteration.

## Boundaries
- Frontend communicates only via `frontend/src/api/client.ts`.
- Backend is UI-agnostic and only returns typed data payloads.
- Engine has no HTTP or framework dependencies; it is pure computation.
- Trading-memory persistence stores immutable exchange facts separately from editable journal metadata.
- C++ owns latency-sensitive event processing; Python owns research, reporting, and model iteration.

## Repo Layout
- `frontend/` React UI + typed API client
- `backend/py/` FastAPI service + engine integration
- `backend/py/src/bmxbt/trading_memory/` local-first trading journal and review services
- `engine_cpp/` C++ replay and trading-memory core
- `backend/py/src/bmxbt/engine/` core models, execution, metrics, optimization
- `sql/` SQLite schema and analytical views
- `shared/` config and shared assets
- `data/` local datasets and caches
- `docs/` design docs and guides
