"""Determinism CI gate (AUDIT.md Phase 19 action #10, Phase 14).

Runs the golden operations (a backtest, a strategy run, and a parameter sweep)
twice against the same sample data and asserts the outputs are byte-identical.
Any nondeterminism -- unstable ordering, unseeded randomness, timestamp leakage
into results -- fails the gate.

Exit code 0 = deterministic, 1 = mismatch (prints which operation drifted).

Nondeterministic fields are excluded on purpose:
  * strategy ``debug.runtime_ms`` is wall-clock timing, not a result.
  * ``created_at`` is not part of any API response body.
Content-hashed run_ids ARE included -- they must be stable across runs, which is
itself part of the determinism guarantee.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import polars as pl

REPO_ROOT = Path(__file__).resolve().parents[2]

_BACKTEST_BODY = {
    "symbol": "BTCUSDT",
    "start": "2025-11-01",
    "end": "2025-11-02",
    "tf": "5m",
    "fees_bps": 2,
    "slippage_model": "bps",
    "slippage_bps": 1,
    "execution_timing": "next_open",
}
_STRATEGY_BODY = {
    "symbol": "BTCUSDT",
    "start": "2025-11-01",
    "end": "2025-11-10",
    "tf": "5m",
    "fees_bps": 2,
    "slippage_bps": 1,
    "strategy_name": "ma_crossover",
    "fast_period": 20,
    "slow_period": 50,
    "use_ema": False,
    "allow_short": True,
}
_SWEEP_BODY = {
    "symbol": "BTCUSDT",
    "start": "2025-11-01",
    "end": "2025-11-05",
    "tf": "5m",
    "fees_bps": 2,
    "slippage_model": "bps",
    "slippage_bps": 1,
    "execution_timing": "next_open",
    "position_mode": "net",
    "strategy_name": "ma_crossover",
    "param_grid": {"fast_period": [10, 20], "slow_period": [50, 80]},
}


def _sha(obj: Any) -> str:
    canonical = json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _generate_sample_bars(data_root: Path) -> None:
    cache_dir = data_root / "cache" / "bars" / "symbol=BTCUSDT" / "tf=5m" / "year=2025"
    cache_dir.mkdir(parents=True, exist_ok=True)
    start_ms = int(datetime(2025, 11, 1, tzinfo=timezone.utc).timestamp() * 1000)
    pl.DataFrame(
        {
            "bar_ts": [start_ms, start_ms + 300_000, start_ms + 600_000],
            "open": [35000.0, 35100.0, 35200.0],
            "high": [35200.0, 35350.0, 35400.0],
            "low": [34800.0, 34950.0, 35100.0],
            "close": [35100.0, 35250.0, 35300.0],
            "volume": [1200.0, 980.0, 1100.0],
        }
    ).write_parquet(cache_dir / "part-sample.parquet")


def _run_pass(data_root: Path) -> Dict[str, Any]:
    # Import after env is set so per-request load_settings() sees the sample roots.
    from bmxbt.api import app
    from bmxbt.http.runtime import RUNS
    from fastapi.testclient import TestClient

    RUNS.clear()  # each pass starts cold, like a fresh process
    client = TestClient(app)
    result: Dict[str, Any] = {}

    bt_id = client.post("/runs", json=_BACKTEST_BODY).json()["data"]["run_id"]
    backtest = {
        "run_id": bt_id,
        "metrics": client.get(f"/runs/{bt_id}/metrics").json()["data"],
        "equity": client.get(f"/runs/{bt_id}/equity").json()["data"],
        "trades": client.get(f"/runs/{bt_id}/trades").json()["data"],
        "blotter": client.get(f"/runs/{bt_id}/blotter").json()["data"],
        "positions": client.get(f"/runs/{bt_id}/positions").json()["data"],
    }
    result["backtest"] = _sha(backtest)
    result["backtest_run_id"] = bt_id
    # Extra rigor: the persisted metrics.json must be byte-identical.
    result["backtest_metrics_json_sha"] = hashlib.sha256(
        (data_root / "runs" / bt_id / "metrics.json").read_bytes()
    ).hexdigest()

    strat = client.post("/runs/strategy", json=_STRATEGY_BODY).json()["data"]
    strat_det = {k: strat[k] for k in ("run_id", "signals", "trades", "equity", "metrics")}
    result["strategy"] = _sha(strat_det)

    sweep = client.post("/runs/sweep", json=_SWEEP_BODY).json()["data"]
    result["sweep"] = _sha(sweep)

    return result


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        data_root = Path(tmp)
        _generate_sample_bars(data_root)
        os.environ["DATA_ROOT"] = str(data_root)
        os.environ["BMXBT_CACHE_ROOT"] = str(data_root / "cache")
        os.environ["BMXBT_LAKE_ROOT"] = str(data_root / "lake")

        pass1 = _run_pass(data_root)
        pass2 = _run_pass(data_root)

    mismatches = [key for key in pass1 if pass1[key] != pass2[key]]
    report = {
        "deterministic": not mismatches,
        "mismatches": mismatches,
        "pass1": pass1,
        "pass2": pass2,
    }
    print(json.dumps(report, indent=2))
    if mismatches:
        print(f"DETERMINISM GATE FAILED: {mismatches}", file=sys.stderr)
        return 1
    print("DETERMINISM GATE PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
