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
- `GET /trading-memory/summary`
- `GET /trading-memory/trades`
- `GET /trading-memory/trades/{trade_id}`
- `POST /trading-memory/trades`
- `PUT /trading-memory/trades/{trade_id}/journal`

## Trading Memory Endpoints
- `GET /trading-memory/summary`
  - Returns aggregate metrics for closed/open trades, realized PnL, plan-follow rate, and top setup/mistake tags.
- `GET /trading-memory/trades?limit=100&status=closed`
  - Returns reconstructed trade rows joined with journal metadata.
- `GET /trading-memory/trades/{trade_id}`
  - Returns one trade lifecycle, its journal entry, and any stored review snapshots.
- `POST /trading-memory/trades`
  - Upserts a reconstructed trade lifecycle from sync/rebuild pipelines.
- `PUT /trading-memory/trades/{trade_id}/journal`
  - Upserts editable journal fields such as setup tag, thesis, confidence, emotion, and mistake tags.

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
  "risk_enabled": true,
  "risk_limits": {
    "max_order_qty": 2.0,
    "max_abs_position_qty": 8.0,
    "max_notional_per_order": 150000.0,
    "max_leverage": 25.0,
    "max_orders_per_min": 180,
    "min_order_interval_ms": 40,
    "max_limit_deviation_bps": 15.0,
    "reduce_only_drawdown_pct": 0.12,
    "cancel_only_drawdown_pct": 0.18,
    "kill_switch_drawdown_pct": 0.25,
    "emergency_volatility_bps": 110.0,
    "emergency_toxicity_score": 0.95
  },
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
    "positions": [],
    "risk_events": [{"ts": 1700000000000, "type": "order_clipped", "reason": "risk_clipped"}]
  },
  "warnings": []
}
```
