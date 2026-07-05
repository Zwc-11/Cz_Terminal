# Benchmarks

Real, reproducible numbers. Timings are environment-dependent (single machine,
best-of-N wall clock); reproduce them locally with the commands below rather than
treating the absolute values as universal.

## Schedule-replay kernel (Stage 6 / Phase 7)

The strategy-free target-position schedule replay (`bmxbt.kernel.schedule_replay`)
is the Backtesting hot path and the first Rust-kernel target. Three implementations
of identical semantics — an explicit Python loop (reference), a vectorized numpy
kernel, and the Rust kernel (`bmxbt_rs.replay_schedule`) — are validated for parity
to 1e-9 before the Rust path may be used as the default.

Input: 1,000,000 trades, 2,000 target-position changes, 5 bps fees.

| Implementation          | Time      | Speedup vs loop | Speedup vs vectorized |
|-------------------------|-----------|-----------------|-----------------------|
| Python reference loop   | 275.4 ms  | 1×              | —                     |
| Python vectorized (numpy) | 42.0 ms | 7×              | 1×                    |
| Rust kernel (`bmxbt_rs`) | 2.4 ms   | 113×            | 17×                   |

Parity: Rust vs the Python reference matches the blotter and equity curve exactly
(max diff 0.0 over 50 random schedules); the parity gate asserts <= 1e-9.

### Reproduce

```powershell
# Build + install the Rust kernel (needs cargo + maturin)
cd backend/rust/rust/bmxbt_rs
python -m maturin build --release -i <path-to-venv-python>
python -m pip install --force-reinstall --no-deps target/wheels/bmxbt_rs-*.whl

# Parity gate (runs the Rust path when bmxbt_rs is installed, skips otherwise)
cd ../../../..
$env:PYTHONPATH="backend/py/src"
python -m pytest backend/py/tests/test_kernel.py -v
```

The `bmxbt.kernel.run_schedule_replay(..., use_rust=True)` dispatcher uses the Rust
kernel when the extension is importable and falls back to the vectorized Python
kernel otherwise, so results are identical whether or not the wheel is built.
