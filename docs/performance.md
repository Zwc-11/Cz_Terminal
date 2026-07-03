# Performance and Memory Strategy

## Streaming I/O

Replay uses streaming iterators over parquet partitions:
- Reads one date partition at a time
- Avoids loading the full dataset into RAM
- Trades and snapshots are merged on the fly

## Caching

- Derived bars are generated incrementally in the replay loop.
- Strategy parameters are parsed once and reused across runs.

## Streaming Output

Replay uses file-based progress heartbeats:
- `data/runs/<run_id>/progress.json` updated every 100-250ms
- SSE polls the progress file and emits `progress` only
- No per-event UI streaming (prevents backpressure)

Artifacts are written on completion:
- `data/runs/<run_id>/result.json` (metrics, equity, blotter, trades)
- `data/runs/<run_id>/perf.json` (decode/replay/strategy/sink timings + RSS)

## C++ Fast Path

- The replay engine can memory-map binary event streams with `--mmap`.
- Split trade/snapshot binaries can be merged in-engine with `--trades/--snapshots`.

## Sweep Optimization

Replay sweeps:
- Use a worker pool capped at CPU cores - 1
- Stream results in batches
- Avoid storing per-combo trade lists
- Persist `sweep_results.parquet` + `topK/topk.json`

## Benchmarks

Run the replay benchmark:
```
python backend/py/scripts/bench_replay.py --symbol BTCUSDT --start 2025-11-01 --end 2025-11-02
```

The script prints events/sec and run time to help size hardware.
