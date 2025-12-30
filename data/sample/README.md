# Sample Data

This folder is reserved for a tiny, GitHub-friendly dataset used for quickstarts and CI.

Generate the sample cache with:

```bash
python tools/dev/generate_sample_data.py --out data/sample
```

This creates a minimal bar cache at:

```
data/sample/cache/bars/symbol=BTCUSDT/tf=5m/year=2025/part-sample.parquet
```

Set `DATA_ROOT=data/sample` to run the backend against the sample dataset.
