"""Parameter-sweep optimizer.

IMPORTANT (honesty note, AUDIT.md Phase 3 / Phase 20): this optimizer sweeps ONLY the
built-in moving-average-crossover template (params: fast_period, slow_period, use_ema,
allow_short). It does NOT execute or optimize the strategy currently open in the editor.
Arbitrary user-strategy sweeps are on the roadmap; until then, treat every optimization
result as an MA-crossover template sweep.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
import itertools
import math
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple

from bmxbt.backtest.metrics import annualized_sharpe_from_returns
from bmxbt.backtest.strategies import calculate_ema, calculate_sma, compute_strategy_metrics

MAX_SWEEP_VALUES = 10000

# Below this many combos, run serially: process startup + IPC dominate for tiny
# grids (AUDIT.md Phase 6), and serial keeps ordering deterministic for free.
_PARALLEL_MIN_COMBOS = 256

METRIC_DIRECTIONS = {
    "sharpe": "max",
    "total_return": "max",
    "max_drawdown": "min",
    "profit_factor": "max",
    "win_rate": "max",
}


@dataclass(frozen=True)
class GridBatch:
    runs: List[Dict[str, Any]]
    completed: int
    total: int
    progress: float
    best: Optional[Dict[str, Any]]


def normalize_engine_mode(value: str) -> str:
    if value in {"fast", "full"}:
        return value
    return "fast"


def cast_param_value(name: str, value: object) -> object:
    if value is None:
        return None
    if name in {"fast_period", "slow_period", "lookback"}:
        if isinstance(value, bool):
            return int(value)
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return value
    if name in {"use_ema", "allow_short"}:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.lower()
            if lowered in {"true", "1", "yes"}:
                return True
            if lowered in {"false", "0", "no"}:
                return False
        return bool(value)
    if name in {"threshold"}:
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    return value


def prepare_ma_cache(
    closes: List[float], periods: List[int]
) -> Dict[str, Dict[int, List[Optional[float]]]]:
    cache: Dict[str, Dict[int, List[Optional[float]]]] = {"sma": {}, "ema": {}}
    for period in periods:
        if period <= 0:
            continue
        if period not in cache["sma"]:
            cache["sma"][period] = calculate_sma(closes, period)
        if period not in cache["ema"]:
            cache["ema"][period] = calculate_ema(closes, period)
    return cache


def collect_ma_periods(param_names: List[str], param_values: List[List[Any]]) -> List[int]:
    periods = set()
    for key in ("fast_period", "slow_period"):
        if key not in param_names:
            continue
        idx = param_names.index(key)
        for value in param_values[idx]:
            try:
                period = int(float(value))
            except (TypeError, ValueError):
                continue
            if period > 0:
                periods.add(period)
    return sorted(periods)


def _run_ma_crossover_metrics(
    timestamps: List[int],
    opens: List[float],
    closes: List[float],
    fast_period: int,
    slow_period: int,
    use_ema: bool,
    allow_short: bool,
    fees_bps: float,
    ma_cache: Optional[Dict[str, Dict[int, List[Optional[float]]]]] = None,
) -> Dict[str, float]:
    if fast_period <= 0 or slow_period <= 0:
        return _empty_metrics()
    if len(closes) < slow_period + 1:
        return _empty_metrics()

    if ma_cache is not None:
        ma_bucket = "ema" if use_ema else "sma"
        fast_ma = ma_cache[ma_bucket].get(fast_period)
        slow_ma = ma_cache[ma_bucket].get(slow_period)
    else:
        ma_fn = calculate_ema if use_ema else calculate_sma
        fast_ma = ma_fn(closes, fast_period)
        slow_ma = ma_fn(closes, slow_period)

    if fast_ma is None or slow_ma is None:
        return _empty_metrics()

    trades: List[Dict[str, Any]] = []
    position = 0.0
    entry_price = 0.0
    entry_ts = 0

    start_idx = max(fast_period, slow_period)
    # Decided on the close of bar i, traded at the open of bar i + 1.
    for i in range(start_idx, len(closes) - 1):
        fast_val = fast_ma[i]
        slow_val = slow_ma[i]
        prev_fast = fast_ma[i - 1]
        prev_slow = slow_ma[i - 1]
        if fast_val is None or slow_val is None:
            continue
        if prev_fast is None or prev_slow is None:
            continue
        price = opens[i + 1]
        ts = int(timestamps[i + 1])

        fast_crossed_above = prev_fast <= prev_slow and fast_val > slow_val
        fast_crossed_below = prev_fast >= prev_slow and fast_val < slow_val

        if fast_crossed_above and position <= 0:
            if position < 0:
                pnl = (entry_price - price) * abs(position)
                trades.append(
                    {
                        "entry_ts": entry_ts,
                        "exit_ts": ts,
                        "side": "short",
                        "entry": entry_price,
                        "exit": price,
                        "qty": abs(position),
                        "pnl": pnl,
                        "fees": 0.0,
                    }
                )
                position = 0.0

            position = 1.0
            entry_price = price
            entry_ts = ts

        elif fast_crossed_below and position >= 0:
            if position > 0:
                pnl = (price - entry_price) * position
                trades.append(
                    {
                        "entry_ts": entry_ts,
                        "exit_ts": ts,
                        "side": "long",
                        "entry": entry_price,
                        "exit": price,
                        "qty": position,
                        "pnl": pnl,
                        "fees": 0.0,
                    }
                )
                position = 0.0

            if allow_short:
                position = -1.0
                entry_price = price
                entry_ts = ts

    metrics = compute_strategy_metrics(trades, fees_bps)
    equity_points = _equity_points_from_trades(trades)
    total_return = _total_return_pct(equity_points)
    max_drawdown = _max_drawdown_pct(equity_points)
    sharpe = _sharpe_from_equity(_daily_equity_points(trades, timestamps))

    return {
        "sharpe": round(float(sharpe), 4),
        "total_return": round(float(total_return), 4),
        "max_drawdown": round(float(max_drawdown), 4),
        "profit_factor": float(metrics.get("profit_factor", 0.0)),
        "win_rate": float(metrics.get("win_rate", 0.0)),
    }


def _empty_metrics() -> Dict[str, float]:
    return {
        "sharpe": 0.0,
        "total_return": 0.0,
        "max_drawdown": 0.0,
        "profit_factor": 0.0,
        "win_rate": 0.0,
    }


def _equity_points_from_trades(trades: List[Dict[str, Any]]) -> List[float]:
    initial_equity = 100_000.0
    equity = initial_equity
    points = [equity]
    for trade in trades:
        equity += float(trade.get("pnl", 0.0)) - float(trade.get("fees", 0.0))
        points.append(equity)
    return points


def _daily_equity_points(trades: List[Dict[str, Any]], timestamps: List[int]) -> List[float]:
    """Equity at the end of every UTC day of the data, days without a trade included. The Sharpe
    ratio is annualized with sqrt(365), which is only right for one point per day."""
    if not timestamps:
        return [100_000.0]
    day_ms = 86_400_000
    first, last = int(timestamps[0]) // day_ms, int(timestamps[-1]) // day_ms
    made = [0.0] * (last - first + 1)
    for trade in trades:
        made[int(trade["exit_ts"]) // day_ms - first] += float(trade.get("pnl", 0.0)) - float(
            trade.get("fees", 0.0)
        )
    points = [100_000.0]
    for value in made:
        points.append(points[-1] + value)
    return points


def _total_return_pct(equity_points: List[float]) -> float:
    if not equity_points:
        return 0.0
    initial_equity = equity_points[0]
    if initial_equity == 0:
        return 0.0
    return (equity_points[-1] - initial_equity) / initial_equity * 100.0


def _max_drawdown_pct(equity_points: List[float]) -> float:
    if not equity_points:
        return 0.0
    max_drawdown = 0.0
    peak = equity_points[0]
    for point in equity_points:
        if point > peak:
            peak = point
        if peak > 0:
            drawdown = (peak - point) / peak * 100.0
            if drawdown > max_drawdown:
                max_drawdown = drawdown
    return max_drawdown


def _sharpe_from_equity(equity_points: List[float]) -> float:
    if len(equity_points) <= 2:
        return 0.0
    returns = []
    for i in range(1, len(equity_points)):
        prev = equity_points[i - 1]
        curr = equity_points[i]
        if prev <= 0:
            continue
        returns.append((curr - prev) / prev)
    # One shared, crypto-daily (sqrt(365)) Sharpe convention across the codebase.
    return annualized_sharpe_from_returns(returns)


def _build_combo_row(
    combo_id: str,
    param_names: List[str],
    combo: Tuple[Any, ...],
    metrics: Dict[str, float],
) -> Dict[str, Any]:
    param_map = dict(zip(param_names, combo))
    return {
        "combo_id": combo_id,
        "params": param_map,
        **param_map,
        "sharpe": metrics.get("sharpe", 0.0),
        "total_return": metrics.get("total_return", 0.0),
        "max_drawdown": metrics.get("max_drawdown", 0.0),
        "profit_factor": metrics.get("profit_factor", 0.0),
        "win_rate": metrics.get("win_rate", 0.0),
    }


def _combo_metrics(
    param_names: List[str],
    combo: Tuple[Any, ...],
    timestamps: List[int],
    opens: List[float],
    closes: List[float],
    ma_cache: Optional[Dict[str, Dict[int, List[Optional[float]]]]],
    engine_mode: str,
    fees_bps: float,
) -> Dict[str, float]:
    param_map = dict(zip(param_names, combo))
    fast_period = cast_param_value("fast_period", param_map.get("fast_period", 20))
    slow_period = cast_param_value("slow_period", param_map.get("slow_period", 50))
    use_ema = cast_param_value("use_ema", param_map.get("use_ema", False))
    allow_short = cast_param_value("allow_short", param_map.get("allow_short", False))

    cache = ma_cache if engine_mode == "fast" else None
    return _run_ma_crossover_metrics(
        timestamps=timestamps,
        opens=opens,
        closes=closes,
        fast_period=int(fast_period) if fast_period is not None else 20,
        slow_period=int(slow_period) if slow_period is not None else 50,
        use_ema=bool(use_ema),
        allow_short=bool(allow_short),
        fees_bps=fees_bps,
        ma_cache=cache,
    )


_WORKER_CTX: Dict[str, Any] = {}


def _init_grid_worker(
    param_names: List[str],
    timestamps: List[int],
    opens: List[float],
    closes: List[float],
    ma_cache: Optional[Dict[str, Dict[int, List[Optional[float]]]]],
    engine_mode: str,
    fees_bps: float,
) -> None:
    # Runs once per worker process: the read-only arrays/cache are pickled a single
    # time here (not per combo), so per-task IPC stays cheap (AUDIT.md Phase 6).
    _WORKER_CTX.clear()
    _WORKER_CTX.update(
        param_names=param_names,
        timestamps=timestamps,
        opens=opens,
        closes=closes,
        ma_cache=ma_cache,
        engine_mode=engine_mode,
        fees_bps=fees_bps,
    )


def _run_combo_batch(indexed_combos: List[Tuple[int, Tuple[Any, ...]]]) -> List[Dict[str, Any]]:
    ctx = _WORKER_CTX
    rows: List[Dict[str, Any]] = []
    for idx, combo in indexed_combos:
        metrics = _combo_metrics(
            ctx["param_names"],
            combo,
            ctx["timestamps"],
            ctx["opens"],
            ctx["closes"],
            ctx["ma_cache"],
            ctx["engine_mode"],
            ctx["fees_bps"],
        )
        rows.append(_build_combo_row(f"COMBO-{idx + 1}", ctx["param_names"], combo, metrics))
    return rows


def iter_grid_rows(
    param_names: List[str],
    param_values: List[List[Any]],
    timestamps: List[int],
    opens: List[float],
    closes: List[float],
    ma_cache: Optional[Dict[str, Dict[int, List[Optional[float]]]]],
    engine_mode: str,
    fees_bps: float,
    max_workers: Optional[int] = None,
) -> Iterable[Dict[str, Any]]:
    if max_workers is None:
        max_workers = max(1, (os.cpu_count() or 2) - 1)

    combos: List[Tuple[int, Tuple[Any, ...]]] = list(enumerate(itertools.product(*param_values)))
    total = len(combos)

    # Serial for small grids or a single worker: deterministic and overhead-free.
    if total < _PARALLEL_MIN_COMBOS or max_workers <= 1:
        for idx, combo in combos:
            metrics = _combo_metrics(
                param_names, combo, timestamps, opens, closes, ma_cache, engine_mode, fees_bps
            )
            yield _build_combo_row(f"COMBO-{idx + 1}", param_names, combo, metrics)
        return

    # CPU-bound work: real parallelism needs processes (threads are GIL-bound).
    # Batch combos so IPC is amortized; executor.map preserves order -> deterministic.
    chunk_size = max(100, math.ceil(total / (max_workers * 4)))
    chunks = [combos[i : i + chunk_size] for i in range(0, total, chunk_size)]
    with ProcessPoolExecutor(
        max_workers=max_workers,
        initializer=_init_grid_worker,
        initargs=(param_names, timestamps, opens, closes, ma_cache, engine_mode, fees_bps),
    ) as executor:
        for rows in executor.map(_run_combo_batch, chunks):
            for row in rows:
                yield row


def iter_grid_batches(
    param_names: List[str],
    param_values: List[List[Any]],
    timestamps: List[int],
    opens: List[float],
    closes: List[float],
    ma_cache: Optional[Dict[str, Dict[int, List[Optional[float]]]]],
    engine_mode: str,
    fees_bps: float,
    metric_key: str,
    chunk_size: int = 25,
    max_workers: Optional[int] = None,
) -> Iterable[GridBatch]:
    total = 1
    for values in param_values:
        total *= len(values)

    completed = 0
    best_row: Optional[Dict[str, Any]] = None
    batch: List[Dict[str, Any]] = []
    direction = METRIC_DIRECTIONS.get(metric_key, "max")

    for row in iter_grid_rows(
        param_names,
        param_values,
        timestamps,
        opens,
        closes,
        ma_cache,
        engine_mode,
        fees_bps,
        max_workers,
    ):
        completed += 1
        metric_value = row.get(metric_key)
        if metric_value is not None:
            if best_row is None:
                best_row = row
            else:
                best_value = best_row.get(metric_key)
                if best_value is None:
                    best_row = row
                elif direction == "min" and metric_value < best_value:
                    best_row = row
                elif direction != "min" and metric_value > best_value:
                    best_row = row

        batch.append(row)
        if len(batch) >= chunk_size:
            progress = round((completed / total) * 100, 2) if total else 0.0
            yield GridBatch(
                runs=batch,
                completed=completed,
                total=total,
                progress=progress,
                best=best_row,
            )
            batch = []

    if batch:
        progress = round((completed / total) * 100, 2) if total else 0.0
        yield GridBatch(
            runs=batch,
            completed=completed,
            total=total,
            progress=progress,
            best=best_row,
        )


def build_surface(
    runs: List[Dict[str, Any]],
    axis_x: str,
    axis_y: str,
    metric: str,
    x_values: List[Any],
    y_values: List[Any],
) -> Dict[str, Any]:
    lookup = {(row.get(axis_x), row.get(axis_y)): row for row in runs}
    z: List[List[Optional[float]]] = []
    for y in y_values:
        row_vals: List[Optional[float]] = []
        for x in x_values:
            entry = lookup.get((x, y))
            row_vals.append(None if entry is None else float(entry.get(metric, 0.0)))
        z.append(row_vals)
    kind = "surface" if _is_numeric(x_values) and _is_numeric(y_values) else "heatmap"
    return {
        "kind": kind,
        "x": x_values,
        "y": y_values,
        "z": z,
        "metric": metric,
        "axis": {"x": axis_x, "y": axis_y},
    }


def _is_numeric(values: List[Any]) -> bool:
    for value in values:
        if isinstance(value, bool):
            return False
        if not isinstance(value, (int, float)):
            return False
    return True
