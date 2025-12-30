# API

All responses are versioned and wrapped in a consistent envelope:

```json
{
  "version": "v1",
  "data": { ... },
  "warnings": []
}
```

## Core Endpoints
- `GET /health`
- `POST /api/strategy/parse`
- `POST /api/strategy/params`
- `GET /market/bars`
- `GET /market/footprint`
- `POST /replay/run`
- `POST /replay/abort`
- `GET /replay/stream` (SSE)
- `POST /runs`
- `GET /runs/{id}/metrics`
- `GET /runs/{id}/equity`
- `GET /runs/{id}/blotter`
- `GET /runs/{id}/trades`
- `GET /runs/{id}/positions`
- `GET /runs/{id}/signals`
- `GET /runs/status`
- `POST /api/optimize/grid`
- `POST /api/optimize/grid/stream` (NDJSON)
- `POST /api/optimize/run`
- `POST /sweep/run` (NDJSON replay sweep)
- `POST /runs/streaming`
- `GET /runs/streaming/{id}/equity`
- `GET /runs/streaming/{id}/trades`
- `POST /runs/sweep`
- `WS /ws/runs/{id}`

## Strategy Params Example
Request:
```json
{
  "language": "python",
  "code": "# @param atr_period int default=14 sweep=10,14,20"
}
```

Response:
```json
{
  "version": "v1",
  "data": {
    "params": [
      {"name": "atr_period", "type": "int", "default": 14, "sweep": [10, 14, 20]}
    ]
  },
  "warnings": []
}
```

## Streaming Optimization Example
`POST /api/optimize/grid/stream` returns NDJSON lines like:
```json
{"version":"v1","event":"batch","batch":[{"combo_id":"COMBO-1","sharpe":1.2}],"completed":25,"total":100,"progress":25.0}
```

## Replay Stream Example
`GET /replay/stream?run_id=REPLAY-xxxx` returns Server-Sent Events:
```
event: meta
data: {"type":"meta","run_id":"REPLAY-1234","events_total":100000}

event: fill
data: {"type":"fill","run_id":"REPLAY-1234","data":{"ts":...,"side":"BUY","qty":1,"price":...}}
```
