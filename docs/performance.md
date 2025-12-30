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

Replay streams incremental updates:
- `progress` events every ~5k events
- `equity` samples downsampled to a max point budget
- `fill` events for blotter updates

## Sweep Optimization

Replay sweeps:
- Use a worker pool capped at CPU cores - 1
- Stream results in batches
- Avoid storing per-combo trade lists

## Benchmarks

Run the replay benchmark:
```
python backend/py/scripts/bench_replay.py --symbol BTCUSDT --start 2025-01-01 --end 2025-01-02
```

The script prints events/sec and run time to help size hardware.
