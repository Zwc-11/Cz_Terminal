"""Run artifact registry (AUDIT.md Phase 10 / Phase 19 action #9).

Persists every backtest/strategy run to ``<data_root>/runs/<run_id>/`` so results
survive a backend restart and are reproducible by content hash.

Design notes
------------
* ``run_id = sha256(kind + params + data_manifest)`` truncated to 16 hex chars.
  Re-running the same config against the same data yields the *same* id and byte
  -identical ``metrics.json`` -- cherry-picking becomes visible because every run
  is addressable and listable.
* ``config.yaml`` is written LAST via an atomic rename. It is the completion
  marker: a directory is a valid run iff ``config.yaml`` exists. A crash mid-write
  therefore leaves an incomplete directory that ``list_runs``/``load`` simply do
  not see -- no partial run is ever surfaced. This is why the loaders below do not
  need defensive per-file error handling.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import polars as pl
import yaml


CONFIG_FILENAME = "config.yaml"  # completion marker, written last (atomic)
METRICS_FILENAME = "metrics.json"
EQUITY_FILENAME = "equity.parquet"
POSITIONS_FILENAME = "positions.parquet"
TRADES_FILENAME = "trades.json"
BLOTTER_FILENAME = "blotter.json"
SIGNALS_FILENAME = "signals.json"

_RUN_ID_LEN = 16


def _canonical_json(payload: Any) -> str:
    """Stable JSON for hashing: sorted keys, no insignificant whitespace."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def compute_run_id(kind: str, params: Dict[str, Any], data_manifest: Dict[str, Any]) -> str:
    payload = {"kind": kind, "params": params, "data": data_manifest}
    digest = hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()
    return digest[:_RUN_ID_LEN]


def data_manifest_from_bars(
    bars: pl.DataFrame,
    *,
    symbol: str,
    tf: str,
    start: str,
    end: str,
) -> Dict[str, Any]:
    """Fingerprint the input data so the run_id changes when the data changes.

    Hashes the load-bearing columns (timestamp + close) as raw bytes, which is
    deterministic for a fixed dataset.
    """
    ts_col = "bar_ts" if "bar_ts" in bars.columns else "ts"
    manifest: Dict[str, Any] = {
        "symbol": symbol,
        "tf": tf,
        "start": start,
        "end": end,
        "rows": int(bars.height),
    }
    if bars.height and ts_col in bars.columns:
        ts_np = bars.get_column(ts_col).to_numpy()
        hasher = hashlib.sha256()
        hasher.update(ts_np.tobytes())
        if "close" in bars.columns:
            hasher.update(bars.get_column("close").to_numpy().tobytes())
        manifest["first_ts"] = int(ts_np[0])
        manifest["last_ts"] = int(ts_np[-1])
        manifest["content_sha256"] = hasher.hexdigest()
    return manifest


def _git_head_sha(start: Path) -> Optional[str]:
    """Best-effort code version for provenance. Returns None when not in a git
    checkout (e.g. an exported tarball) -- git is an external dependency that can
    legitimately be absent. Not part of the run_id."""
    for base in (start, *start.parents):
        git_dir = base / ".git"
        if not git_dir.is_dir():
            continue
        head = git_dir / "HEAD"
        if not head.exists():
            return None
        content = head.read_text(encoding="utf-8").strip()
        if not content.startswith("ref:"):
            return content
        ref = content.split(":", 1)[1].strip()
        ref_path = git_dir / ref
        if ref_path.exists():
            return ref_path.read_text(encoding="utf-8").strip()
        packed = git_dir / "packed-refs"
        if packed.exists():
            for line in packed.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and line.endswith(ref):
                    return line.split(" ", 1)[0]
        return None
    return None


def _to_frame(data: object) -> pl.DataFrame:
    if isinstance(data, pl.DataFrame):
        return data
    if isinstance(data, list):
        return pl.DataFrame(data) if data else pl.DataFrame()
    return pl.DataFrame()


def _write_frame(df: pl.DataFrame, path: Path) -> None:
    # Polars cannot round-trip a zero-column parquet, so a frame with no columns
    # (a run that recorded no rows at all) is represented by the file's absence.
    # This branch is exercised by test_persistence_survives_new_registry_instance.
    if df.width == 0:
        return
    df.write_parquet(path)


def _read_frame(path: Path) -> pl.DataFrame:
    # Absence == the run recorded no rows (see _write_frame); return empty frame.
    if not path.exists():
        return pl.DataFrame()
    return pl.read_parquet(path)


def _atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


@dataclass
class RunRegistry:
    """Durable, content-addressed store of run artifacts under ``runs_root``."""

    runs_root: Path

    def run_dir(self, run_id: str) -> Path:
        return self.runs_root / run_id

    def exists(self, run_id: str) -> bool:
        return (self.run_dir(run_id) / CONFIG_FILENAME).exists()

    def save(
        self,
        run_id: str,
        *,
        kind: str,
        params: Dict[str, Any],
        data_manifest: Dict[str, Any],
        metrics: Dict[str, Any],
        equity: object,
        trades: List[Dict[str, Any]],
        positions: object = None,
        blotter: Optional[List[Dict[str, Any]]] = None,
        signals: Optional[List[Dict[str, Any]]] = None,
        strategy: Optional[str] = None,
        created_at: Optional[str] = None,
    ) -> Path:
        run_dir = self.run_dir(run_id)
        run_dir.mkdir(parents=True, exist_ok=True)

        # Data files first; config.yaml (the completion marker) is written last.
        _write_frame(_to_frame(equity), run_dir / EQUITY_FILENAME)
        _write_frame(_to_frame(positions), run_dir / POSITIONS_FILENAME)
        (run_dir / TRADES_FILENAME).write_text(
            json.dumps(trades, default=str), encoding="utf-8"
        )
        (run_dir / BLOTTER_FILENAME).write_text(
            json.dumps(blotter or [], default=str), encoding="utf-8"
        )
        if signals is not None:
            (run_dir / SIGNALS_FILENAME).write_text(
                json.dumps(signals, default=str), encoding="utf-8"
            )
        # metrics.json: sorted keys => byte-identical for identical metrics.
        (run_dir / METRICS_FILENAME).write_text(
            json.dumps(metrics, sort_keys=True, indent=2, default=str), encoding="utf-8"
        )

        config = {
            "run_id": run_id,
            "kind": kind,
            "strategy": strategy,
            "created_at": created_at or datetime.now(tz=timezone.utc).isoformat(),
            "code_version": _git_head_sha(run_dir),
            "params": params,
            "data": data_manifest,
        }
        _atomic_write_text(run_dir / CONFIG_FILENAME, yaml.safe_dump(config, sort_keys=True))
        return run_dir

    def load(self, run_id: str) -> Optional[Dict[str, Any]]:
        run_dir = self.run_dir(run_id)
        config_path = run_dir / CONFIG_FILENAME
        if not config_path.exists():
            return None
        config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        metrics = json.loads((run_dir / METRICS_FILENAME).read_text(encoding="utf-8"))
        equity = _read_frame(run_dir / EQUITY_FILENAME)
        positions = _read_frame(run_dir / POSITIONS_FILENAME)
        trades = json.loads((run_dir / TRADES_FILENAME).read_text(encoding="utf-8"))
        blotter = json.loads((run_dir / BLOTTER_FILENAME).read_text(encoding="utf-8"))
        record: Dict[str, Any] = {
            "type": config.get("kind"),
            "strategy": config.get("strategy"),
            "created_at": config.get("created_at"),
            "config": config,
            "metrics": metrics,
            "equity": equity,
            "positions": positions,
            "trades": trades,
            "blotter": blotter,
        }
        signals_path = run_dir / SIGNALS_FILENAME
        if signals_path.exists():
            record["signals"] = json.loads(signals_path.read_text(encoding="utf-8"))
        return record

    def list_runs(self) -> List[Dict[str, Any]]:
        if not self.runs_root.exists():
            return []
        summaries: List[Dict[str, Any]] = []
        for config_path in self.runs_root.glob(f"*/{CONFIG_FILENAME}"):
            config = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
            metrics_path = config_path.parent / METRICS_FILENAME
            metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
            data = config.get("data", {})
            summaries.append(
                {
                    "run_id": config.get("run_id", config_path.parent.name),
                    "type": config.get("kind"),
                    "strategy": config.get("strategy"),
                    "symbol": data.get("symbol"),
                    "tf": data.get("tf"),
                    "start": data.get("start"),
                    "end": data.get("end"),
                    "created_at": config.get("created_at"),
                    "metrics": metrics,
                }
            )
        summaries.sort(key=lambda row: row.get("created_at") or "", reverse=True)
        return summaries



def _flatten_config(config: Dict[str, Any]) -> Dict[str, Any]:
    """One-level dotted flatten of a run config, dropping volatile identity fields
    (created_at, run_id) that always differ and carry no comparison signal."""
    flat: Dict[str, Any] = {}
    for key, value in (config or {}).items():
        if key in ("created_at", "run_id"):
            continue
        if isinstance(value, dict):
            for sub_key, sub_value in value.items():
                flat[f"{key}.{sub_key}"] = sub_value
        else:
            flat[key] = value
    return flat


def diff_runs(base: Dict[str, Any], other: Dict[str, Any]) -> Dict[str, Any]:
    """Compare two loaded run records: config keys whose values differ, plus a
    per-metric delta (other - base) where both metrics are numeric."""
    base_cfg = _flatten_config(base.get("config", {}))
    other_cfg = _flatten_config(other.get("config", {}))
    config_diff: List[Dict[str, Any]] = []
    for key in sorted(set(base_cfg) | set(other_cfg)):
        base_value = base_cfg.get(key)
        other_value = other_cfg.get(key)
        if base_value != other_value:
            config_diff.append({"key": key, "base": base_value, "other": other_value})

    base_metrics = base.get("metrics", {}) or {}
    other_metrics = other.get("metrics", {}) or {}
    metric_diff: List[Dict[str, Any]] = []
    for key in sorted(set(base_metrics) | set(other_metrics)):
        base_value = base_metrics.get(key)
        other_value = other_metrics.get(key)
        delta = None
        if (
            isinstance(base_value, (int, float))
            and isinstance(other_value, (int, float))
            and not isinstance(base_value, bool)
            and not isinstance(other_value, bool)
        ):
            delta = other_value - base_value
        metric_diff.append(
            {"metric": key, "base": base_value, "other": other_value, "delta": delta}
        )
    return {"config_diff": config_diff, "metric_diff": metric_diff}
