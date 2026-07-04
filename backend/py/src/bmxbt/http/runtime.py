from __future__ import annotations

import json
import os
import re
import struct
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from bmxbt.artifacts import RunRegistry
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.logging_utils import configure_logging, get_logger


configure_logging()
logger = get_logger(__name__)

API_VERSION = "v1"
# In-process warm cache. The durable source of truth is the on-disk RunRegistry
# (see get_run/list_persisted_runs); RUNS only avoids re-reading disk within the
# life of one process. Runs therefore survive a backend restart.
RUNS: Dict[str, Dict[str, object]] = {}
REPLAY_RUNS: Dict[str, Dict[str, object]] = {}


def get_registry() -> RunRegistry:
    from bmxbt.config import load_settings

    return RunRegistry(load_settings().data_root / "runs")


def get_run(run_id: str) -> Optional[Dict[str, object]]:
    """Return a run from the in-process cache, else load it from the registry.

    The registry read is persistence (runs must survive restart / deep links),
    not a speculative fallback: a cache miss after restart is the normal path.
    """
    cached = RUNS.get(run_id)
    if cached is not None:
        return cached
    return get_registry().load(run_id)


def list_persisted_runs() -> List[Dict[str, Any]]:
    return get_registry().list_runs()


def json_default(value: Any) -> object:
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return str(value)


def atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload)
    for attempt in range(3):
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(data, encoding="utf-8")
        try:
            tmp.replace(path)
            return
        except PermissionError:
            try:
                path.write_text(data, encoding="utf-8")
                return
            except PermissionError:
                time.sleep(0.02 * (attempt + 1))
    path.write_text(data, encoding="utf-8")


_EVENT_BIN_HEADER_FMT = "<4sHHIQQQ"
_EVENT_BIN_HEADER_SIZE = struct.calcsize(_EVENT_BIN_HEADER_FMT)
_ON_TRADE_RE = re.compile(r"^\s*def\s+on_trade\s*\(", re.MULTILINE)
_ON_SNAPSHOT_RE = re.compile(r"^\s*def\s+on_snapshot\s*\(", re.MULTILINE)


def read_event_bin_header(path: Path) -> Optional[Dict[str, int]]:
    try:
        with path.open("rb") as handle:
            header = handle.read(_EVENT_BIN_HEADER_SIZE)
        if len(header) != _EVENT_BIN_HEADER_SIZE:
            return None
        magic, version, depth_levels, record_size, event_count, start_ts, end_ts = struct.unpack(
            _EVENT_BIN_HEADER_FMT, header
        )
    except Exception:
        return None
    if magic != b"BMXE":
        return None
    return {
        "version": int(version),
        "depth_levels": int(depth_levels),
        "record_size": int(record_size),
        "event_count": int(event_count),
        "start_ts": int(start_ts),
        "end_ts": int(end_ts),
    }


def event_bin_complete(path: Path) -> bool:
    header = read_event_bin_header(path)
    if not header or header["event_count"] <= 0:
        return False
    expected = _EVENT_BIN_HEADER_SIZE + header["event_count"] * header["record_size"]
    try:
        return path.stat().st_size >= expected
    except FileNotFoundError:
        return False


def strategy_needs_event_callbacks(source: str) -> bool:
    if not source:
        return False
    return bool(_ON_TRADE_RE.search(source) or _ON_SNAPSHOT_RE.search(source))


def cap_order_qty_for_bar(
    max_leverage: float,
    side: int,
    qty: float,
    price: float,
    portfolio: PortfolioState,
) -> float:
    if not max_leverage or max_leverage <= 0:
        return qty
    if price <= 0:
        return qty if portfolio.position.qty * side < 0 else 0.0
    equity = portfolio.mark(price)
    if equity <= 0:
        return qty if portfolio.position.qty * side < 0 else 0.0
    max_pos_qty = max(equity * max_leverage / price, 0.0)
    pos_qty = portfolio.position.qty
    if pos_qty * side < 0:
        closing_qty = min(abs(pos_qty), qty)
        remaining_qty = qty - closing_qty
        if remaining_qty <= 0:
            return closing_qty
        remaining_qty = min(remaining_qty, max_pos_qty)
        return closing_qty + remaining_qty
    allowed = max_pos_qty - abs(pos_qty)
    if allowed <= 0:
        return 0.0
    return min(qty, allowed)


def read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows


def find_cpp_engine(repo_root: Path) -> Optional[Path]:
    candidates = [
        repo_root / "engine_cpp" / "build" / "replay_engine.exe",
        repo_root / "engine_cpp" / "build" / "replay_engine",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def load_result_from_dir(run_dir: Path, timeout_s: float = 0.0) -> Optional[Dict[str, Any]]:
    if not run_dir:
        return None
    candidate = run_dir / "result.json"
    deadline = time.time() + max(timeout_s, 0.0)
    while True:
        if candidate.exists():
            try:
                return json.loads(candidate.read_text(encoding="utf-8"))
            except Exception:
                return None
        if time.time() >= deadline:
            return None
        time.sleep(0.1)


def should_use_cpp(repo_root: Path) -> bool:
    # Default OFF. Never silently route replay through a committed binary that may not
    # match the checked-in C++ sources -- that is a reproducibility and trust hazard
    # (AUDIT.md Phase 3 engine_cpp, Phase 18 Stage 0). Requires explicit opt-in AND a
    # present binary; flip on only once a Python<->C++ parity suite exists.
    flag = os.getenv("BMXBT_CPP_ENGINE", "off").lower()
    if flag in {"1", "true", "yes", "on"}:
        return find_cpp_engine(repo_root) is not None
    return False


def compute_drawdowns(equity_rows: List[Dict[str, Any]]) -> None:
    peak = None
    for row in equity_rows:
        equity = float(row.get("equity", 0.0))
        if peak is None or equity > peak:
            peak = equity
        drawdown = 0.0
        if peak and peak > 0:
            drawdown = (equity - peak) / peak
        row["drawdown"] = drawdown
