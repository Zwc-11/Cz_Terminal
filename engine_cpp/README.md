# C++ Replay And Trading Memory Core

This directory contains the C++20 hot-path runtime for Cz Terminal. It currently includes:
- replay engine scaffolding for deterministic event playback
- strategy plugin support
- trading-memory core scaffolding for exchange event normalization, trade reconstruction, and rule evaluation

The design intent is:
- C++ owns latency-sensitive live/event-driven logic
- Python owns analytics, reporting, and ML iteration

## Build
```bash
cmake -S engine_cpp -B engine_cpp/build
cmake --build engine_cpp/build --config Release
```

This also builds a sample strategy plugin:
- Windows (MinGW): `engine_cpp/build/plugins/sample_strategy/libsample_strategy.dll`
- Linux: `engine_cpp/build/plugins/sample_strategy/libsample_strategy.so`

## Binary Event Format
The engine reads a fixed-width binary stream (`events.bin`) built from parquet data.

File header (little-endian):
- magic: `BMXE` (4 bytes)
- version: uint16
- depth_levels: uint16
- record_size: uint32
- event_count: uint64
- start_ts: uint64 (ms)
- end_ts: uint64 (ms)

Each record:
- `EventRecord` (ts, type, side, price, qty)
- levels: `depth_levels * 4` float32 values
  - bids_px, bids_qty, asks_px, asks_qty

Build with:
```bash
python -m tools.build_event_bin --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02 --out data/events/BTCUSDT.bin
```
If the requested range has no data, the tool will auto-clamp to the available coverage range.

## Run
```bash
engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --output data/runs/CPP-TEST --bar-interval-ms 60000
```
When the replay finishes, the engine prints `done events=<count>` to stdout. That count is the
number of events processed from the binary stream.

Artifacts:
- `progress.json`
- `equity.jsonl`
- `blotter.jsonl`
- `metrics.json`
- `perf.json`

### Verify a Binary Stream
```bash
engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --verify-data
```

### CLI Options
- `--fill-model` : `optimistic|conservative|probabilistic`
- `--market-fill` : `mid|top|depth`
- `--slippage-bps` : apply bps slippage to market orders
- `--queue-alpha` : queue weight for conservative/probabilistic fills
- `--latency-ms` : simulated order latency
- `--seed` : RNG seed for probabilistic fills
- `--deterministic` : `true|false`
- `--trade-through` : reduce top-of-book levels on trades
- `--mmap` : memory-map the input file

### Split Inputs (C++ Merge)
Build split binaries and merge in the engine:
```bash
python -m tools.build_event_bin --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02 --out data/events/BTCUSDT.bin --split
```
Run with:
```bash
engine_cpp/build/replay_engine --trades data/events/BTCUSDT_trades.bin --snapshots data/events/BTCUSDT_snapshots.bin --output data/runs/CPP-TEST
```

## Strategy Plugins (DLL/SO)
Example usage with the sample plugin:
```bash
engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --output data/runs/CPP-TEST --strategy-plugin engine_cpp/build/plugins/sample_strategy/libsample_strategy.dll
```

## Python Strategy Bridge (Optional)
The engine can write bars to a feed file and read orders from a Python process without blocking.

1) Start the Python bridge (separate process):
```bash
python -m bmxbt.strategy_bridge --config data/runs/CPP-TEST/bridge.json
```

Example `bridge.json`:
```json
{
  "bar_feed": "data/runs/CPP-TEST/bar_feed.jsonl",
  "orders_out": "data/runs/CPP-TEST/orders.json",
  "strategy_source": "def on_bar(bars):\n    if len(bars) < 2:\n        return None\n    return {\"side\": \"buy\", \"qty\": 1}",
  "params": {}
}
```

2) Run the engine with a bridge directory:
```bash
engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --output data/runs/CPP-TEST --python-bridge data/runs/CPP-TEST
```

The bridge reads `bar_feed.jsonl` and writes `orders.json` in the same directory.

### Bridge Commands
Each entry in `orders.json` may be:
- New order: `{ "side": "buy", "qty": 1, "type": "market" }`
- Cancel: `{ "action": "cancel", "order_id": 1 }`
- Replace: `{ "action": "replace", "order_id": 1, "qty": 2, "price": 100.5 }`
