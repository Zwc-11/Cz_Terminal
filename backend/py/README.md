# bmxbt (Backend Python)

FastAPI service + engine for the quant backtesting terminal.

## Install
```bash
python -m pip install -e backend/py[dev]
```

From `backend/py`:
```bash
python -m pip install -e .[dev]
```

## Run API
```bash
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000
```

## Config
- Default file: `shared/config/config.yaml`
- Overrides: `DATA_ROOT`, `BMXBT_RAW_ROOT`, `BMXBT_LAKE_ROOT`, `BMXBT_CACHE_ROOT`, `BMXBT_DEPTH_LEVELS`, `BMXBT_TIMESTAMP_UNIT`, `BMXBT_SEED`, or `BMXBT_CONFIG`

## API Envelope
All responses are wrapped:
```json
{"version": "v1", "data": { ... }, "warnings": []}
```

## Key Endpoints
- `GET /health`
- `POST /api/strategy/parse`
- `POST /api/strategy/params`
- `GET /market/bars`
- `GET /market/footprint`
- `POST /runs`
- `GET /runs/{id}/metrics`
- `GET /runs/{id}/equity`
- `GET /runs/{id}/blotter`
- `GET /runs/{id}/trades`
- `GET /runs/{id}/positions`
- `GET /runs/{id}/signals`
- `POST /api/optimize/grid`
- `POST /api/optimize/grid/stream`
- `POST /runs/streaming`
- `GET /runs/streaming/{id}/equity`
- `GET /runs/streaming/{id}/trades`
- `WS /ws/runs/{id}`
