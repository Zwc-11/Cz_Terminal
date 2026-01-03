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
- `GET /replay/results`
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

## Replay Run Example
`POST /replay/run` request body:
```json
{
  "symbol": "BTCUSDT",
  "start": "2025-11-01",
  "end": "2025-11-02",
  "bar_interval": "1m",
  "fees_bps": 2.0,
  "fill_model": "conservative",
  "market_fill": "depth",
  "slippage_bps": 0.0,
  "queue_alpha": 0.6,
  "latency_ms": 0,
  "seed": 42,
  "deterministic": true,
  "strategy_source": "def on_bar(bars):\n    return None"
}
```

## Replay Stream Example
`GET /replay/stream?run_id=REPLAY-xxxx` returns Server-Sent Events:
```
event: progress
data: {"run_id":"REPLAY-1234","stage":"replay","processed_events":25000,"total_events_est":100000,"pct":25.0,"ev_per_s":12000.5,"ts":1700000000000}

event: complete
data: {"type":"complete","run_id":"REPLAY-1234","metrics":{...},"events_processed":100000,"result_url":"/replay/results?run_id=REPLAY-1234"}
```

## Replay Results Example
`GET /replay/results?run_id=REPLAY-xxxx` returns:
```json
{
  "version": "v1",
  "data": {
    "metrics": {"sharpe": 1.2, "total_return": 0.42},
    "equity": [{"ts": 1700000000000, "equity": 100000.0}],
    "blotter": [{"ts": 1700000000000, "side": "BUY", "qty": 1, "price": 100.0, "fee": 0.02}],
    "trades": [],
    "positions": []
  },
  "warnings": []
}
```
