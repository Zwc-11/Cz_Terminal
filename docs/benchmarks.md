# Benchmarks

## Methodology
Benchmarks are run on the sample dataset in `data/sample` with a fixed seed and a single symbol/timeframe.

### Setup
```bash
python tools/dev/generate_sample_data.py
```

### Backend Run (example)
```bash
python -m uvicorn bmxbt.api:app --host 127.0.0.1 --port 8000
```

### Sweep Benchmark
```bash
python - <<'PY'
from time import perf_counter
import httpx

payload = {
    "symbol": "BTCUSDT",
    "start": "2025-11-01",
    "end": "2025-11-02",
    "tf": "5m",
    "fees_bps": 2.0,
    "param_grid": {"fast_period": [10, 20, 30], "slow_period": [50, 100, 150]}
}

start = perf_counter()
resp = httpx.post("http://127.0.0.1:8000/api/optimize/grid", json=payload, timeout=60)
resp.raise_for_status()
print("elapsed_s", perf_counter() - start)
PY
```

### Replay Benchmark
```bash
python backend/py/scripts/bench_replay.py --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02 --bar-interval 1m
```

### C++ Replay (optional)
```bash
engine_cpp/build/replay_engine --input data/events/BTCUSDT.bin --output data/runs/CPP-BENCH --bar-interval-ms 60000 --mmap
```

Replay runs also write a perf report to:
```
data/runs/<run_id>/perf.json
```
Use this for decode/replay/strategy/sink timing and RSS.

## Report Template
| Scenario | Dataset | Combos | Mode | Time (s) | Peak RSS | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| Python replay | BTCUSDT 2025-11-01..2025-11-02 | n/a | replay | 22.70 | n/a | 13,165,564 events, 579,902 ev/s |
| C++ replay | BTCUSDT 2025-11-01..2025-11-02 | n/a | replay | 1.47 | 1467 MB | 4,510,262 events, 3.08M ev/s (mmap) |
| Sample sweep | data/sample | 9 | fast | TBD | TBD | Fill after run |

Store updated results in this file when you run local benchmarks.
