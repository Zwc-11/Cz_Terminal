from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
import re
import struct
import time
import uuid
import itertools
import concurrent.futures
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, Generic, Iterable, List, Optional, TypeVar
from queue import Queue, Empty
import threading

from fastapi import FastAPI, HTTPException, WebSocket, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
import polars as pl

from bmxbt.api_helpers import load_market_bars
from bmxbt.backtest.engine import Order, TradeFill, execute_orders
from bmxbt.backtest.strategies import compute_strategy_metrics
from bmxbt.engine.metrics import compute_metrics
from bmxbt.engine.optimization import (
    METRIC_DIRECTIONS,
    build_surface,
    cast_param_value,
    collect_ma_periods,
    iter_grid_batches,
    iter_grid_rows,
    normalize_engine_mode,
    prepare_ma_cache,
)
from bmxbt.engine.replay import (
    FillModel,
    MarketFillModel,
    MarketReplayEngine,
    ReplayConfig,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    load_python_strategy,
)
from bmxbt.engine.replay.models import Fill
from bmxbt.engine.replay.portfolio import PortfolioState
from bmxbt.engine.replay.market_state import MarketState
from bmxbt.engine.replay.recorder import ReplayRecorder
from bmxbt.engine.replay.bin_writer import build_event_bin_ms
from bmxbt.engine.replay.perf import PerfTracker
from bmxbt.engine.replay.engine import build_trades_from_fills
from bmxbt.engine.replay.metrics import compute_replay_metrics
from bmxbt.config import load_settings
from bmxbt.io.scan import scan_lake_ts
from bmxbt.logging_utils import configure_logging, get_logger
from bmxbt.strategy_parser import (
    build_strategy_id,
    parse_strategy_params,
    parse_strategy_params_with_warnings,
)
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms

configure_logging()
logger = get_logger(__name__)


def _json_default(value: Any) -> object:
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            return str(value)
    return str(value)

app = FastAPI(title="bmxbt API", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

RUNS: Dict[str, Dict[str, object]] = {}
REPLAY_RUNS: Dict[str, Dict[str, object]] = {}

API_VERSION = "v1"
T = TypeVar("T")


def _atomic_write_json(path: Path, payload: Dict[str, Any]) -> None:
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


def _read_event_bin_header(path: Path) -> Optional[Dict[str, int]]:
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


def _event_bin_complete(path: Path) -> bool:
    header = _read_event_bin_header(path)
    if not header or header["event_count"] <= 0:
        return False
    expected = _EVENT_BIN_HEADER_SIZE + header["event_count"] * header["record_size"]
    try:
        return path.stat().st_size >= expected
    except FileNotFoundError:
        return False


_ON_TRADE_RE = re.compile(r"^\s*def\s+on_trade\s*\(", re.MULTILINE)
_ON_SNAPSHOT_RE = re.compile(r"^\s*def\s+on_snapshot\s*\(", re.MULTILINE)


def _strategy_needs_event_callbacks(source: str) -> bool:
    if not source:
        return False
    return bool(_ON_TRADE_RE.search(source) or _ON_SNAPSHOT_RE.search(source))


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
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


def _find_cpp_engine(repo_root: Path) -> Optional[Path]:
    candidates = [
        repo_root / "engine_cpp" / "build" / "replay_engine.exe",
        repo_root / "engine_cpp" / "build" / "replay_engine",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _load_result_from_dir(run_dir: Path, timeout_s: float = 0.0) -> Optional[Dict[str, Any]]:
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


def _should_use_cpp(repo_root: Path) -> bool:
    flag = os.getenv("BMXBT_CPP_ENGINE", "auto").lower()
    if flag in {"0", "false", "no"}:
        return False
    if flag in {"1", "true", "yes"}:
        return True
    return _find_cpp_engine(repo_root) is not None


def _compute_drawdowns(equity_rows: List[Dict[str, Any]]) -> None:
    peak = None
    for row in equity_rows:
        equity = float(row.get("equity", 0.0))
        if peak is None or equity > peak:
            peak = equity
        drawdown = 0.0
        if peak and peak > 0:
            drawdown = (equity - peak) / peak
        row["drawdown"] = drawdown


class ApiResponse(BaseModel, Generic[T]):
    version: str = Field(default=API_VERSION)
    data: T
    warnings: List[str] = Field(default_factory=list)


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class RunRequest(BaseModel):
    symbol: str
    start: str = ""
    end: str = ""
    tf: str = "5m"
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_model: str = Field(default="depth")
    slippage_bps: float = Field(default=0.0, ge=0)
    strategy_code: str = ""
    language: str = "python"
    execution_timing: str = Field(default="next_open")
    max_leverage: float = Field(default=1.0, ge=1.0)
    position_mode: str = Field(default="net")


class SweepRequest(BaseModel):
    symbol: str
    start: str = ""
    end: str = ""
    tf: str = "5m"
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_model: str = Field(default="depth")
    slippage_bps: float = Field(default=0.0, ge=0)
    execution_timing: str = Field(default="next_open")
    max_leverage: float = Field(default=1.0, ge=1.0)
    position_mode: str = Field(default="net")
    strategy_name: str = Field(default="ma_crossover")
    param_grid: Dict[str, List[float]] = Field(default_factory=dict)


class RunResponse(BaseModel):
    run_id: str


class SweepResponse(BaseModel):
    runs: List[Dict[str, object]]
    best_by_sharpe: Optional[str]
    best_by_pnl: Optional[str]
    best: Optional[Dict[str, object]]


class StrategyParseRequest(BaseModel):
    language: str
    source: str


class StrategyParam(BaseModel):
    name: str
    type: str
    default: Optional[Any] = None
    sweep: Optional[List[Any]] = None
    opt: Optional[Dict[str, Any]] = None
    choices: Optional[List[Any]] = None


class StrategyParseResponse(BaseModel):
    strategy_id: str
    params: List[StrategyParam]


class StrategyParamsRequest(BaseModel):
    language: str
    code: str


class StrategyParamSpec(BaseModel):
    name: str
    type: str
    default: Optional[Any] = None
    sweep: List[Any] = Field(default_factory=list)


class StrategyParamsData(BaseModel):
    params: List[StrategyParamSpec]


class OptimizationDataset(BaseModel):
    symbol: str
    start: str
    end: str
    timeframe: str


class OptimizationParam(BaseModel):
    name: str
    values: List[Any]


class OptimizationAxis(BaseModel):
    x: Optional[str] = None
    y: Optional[str] = None


class OptimizationRequest(BaseModel):
    strategy_source: str
    language: str
    dataset: OptimizationDataset
    metric: str = Field(default="sharpe")
    params: List[OptimizationParam]
    axis: Optional[OptimizationAxis] = None
    fees_bps: float = Field(default=2.0, ge=0)
    engine_mode: str = Field(default="fast")
    include_surface: bool = Field(default=False)


class OptimizationSurface(BaseModel):
    kind: str
    x: List[Any]
    y: List[Any]
    z: List[List[Optional[float]]]
    metric: str
    axis: Dict[str, str]


class OptimizationResponse(BaseModel):
    runs: List[Dict[str, Any]]
    best: Optional[Dict[str, Any]]
    surface: Optional[OptimizationSurface]


class HealthStatus(BaseModel):
    status: str


class MarketBar(ApiModel):
    ts: int
    open: float
    high: float
    low: float
    close: float
    volume: float


class MarketBarsData(BaseModel):
    rows: List[MarketBar]
    count: int
    source: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None


class FootprintBin(ApiModel):
    price: float
    buy_vol: float
    sell_vol: float
    total: float
    delta: float
    imbalance: str


class FootprintSummary(ApiModel):
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    close: Optional[float] = None
    volume: Optional[float] = None
    delta: Optional[float] = None
    buy_vol: Optional[float] = None
    sell_vol: Optional[float] = None
    trade_count: Optional[int] = None


class FootprintData(BaseModel):
    bins: List[FootprintBin]
    summary: FootprintSummary
    candle_ts: int
    bin_size: float
    source: str
    message: Optional[str] = None


class EquityPoint(ApiModel):
    ts: int
    equity: float
    drawdown: Optional[float] = None
    drawdown_pct: Optional[float] = None


class BlotterRow(ApiModel):
    ts: int
    side: str
    qty: float
    price: float
    fee: float
    pnl: Optional[float] = None
    position: Optional[float] = None


class TradeRow(ApiModel):
    entry_ts: Optional[int] = None
    exit_ts: Optional[int] = None
    ts_entry: Optional[int] = None
    ts_exit: Optional[int] = None
    side: Optional[str] = None
    entry: Optional[float] = None
    exit: Optional[float] = None
    entry_price: Optional[float] = None
    exit_price: Optional[float] = None
    qty: Optional[float] = None
    pnl: Optional[float] = None
    fees: Optional[float] = None
    reason: Optional[str] = None


class PositionRow(ApiModel):
    ts: int
    position_qty: float
    avg_price: float
    unrealized_pnl: float


class SignalRow(ApiModel):
    ts: int
    type: str
    price: float
    reason: Optional[str] = None


class EquityData(BaseModel):
    rows: List[EquityPoint]


class BlotterData(BaseModel):
    rows: List[BlotterRow]


class TradesData(BaseModel):
    rows: List[TradeRow]


class PositionsData(BaseModel):
    rows: List[PositionRow]


class SignalsData(BaseModel):
    signals: List[SignalRow]


class StrategyRunData(BaseModel):
    run_id: str
    signals: List[SignalRow] = Field(default_factory=list)
    trades: List[TradeRow] = Field(default_factory=list)
    equity: List[EquityPoint] = Field(default_factory=list)
    metrics: Dict[str, Any] = Field(default_factory=dict)
    debug: Optional[Dict[str, Any]] = None


class OptimizationRunData(BaseModel):
    run_id: Optional[str] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)


class StreamingRunData(BaseModel):
    run_id: str
    mode: str
    events_processed: int
    trades_processed: int
    metrics: Dict[str, Any]


class RunStatusData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    active: bool
    id: Optional[str] = None
    progress: int = 0
    events_per_sec: int = Field(default=0, serialization_alias="eventsPerSec")


@app.get("/health", response_model=ApiResponse[HealthStatus])
def health() -> ApiResponse[HealthStatus]:
    return ApiResponse(data=HealthStatus(status="ok"))


@app.post("/api/strategy/parse", response_model=ApiResponse[StrategyParseResponse])
def parse_strategy(request: StrategyParseRequest) -> ApiResponse[StrategyParseResponse]:
    params = parse_strategy_params(request.language, request.source)
    payload = StrategyParseResponse(
        strategy_id=build_strategy_id(request.language, request.source),
        params=[StrategyParam(**param) for param in params],
    )
    return ApiResponse(data=payload)


@app.post("/api/strategy/params", response_model=ApiResponse[StrategyParamsData])
def parse_strategy_params_endpoint(
    request: StrategyParamsRequest,
) -> ApiResponse[StrategyParamsData]:
    params, warnings = parse_strategy_params_with_warnings(
        request.language, request.code
    )
    payload = StrategyParamsData(params=[StrategyParamSpec(**param) for param in params])
    return ApiResponse(data=payload, warnings=warnings)


@app.get("/market/bars", response_model=ApiResponse[MarketBarsData])
def market_bars(
    symbol: str,
    tf: str = "5m",
    start: str | None = None,
    end: str | None = None,
) -> ApiResponse[MarketBarsData]:
    settings = load_settings()
    logger.info(
        "market_bars symbol=%s tf=%s start=%s end=%s data_root=%s cache_root=%s lake_root=%s",
        symbol,
        tf,
        start,
        end,
        settings.data_root,
        settings.cache_root,
        settings.lake_root,
    )
    try:
        bars, meta = load_market_bars(
            settings.cache_root, settings.lake_root, symbol, tf, start, end
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    logger.info(
        "market_bars_loaded symbol=%s tf=%s rows=%s source=%s",
        symbol,
        tf,
        bars.height,
        meta.get("source"),
    )
    rows = [
        {
            "ts": int(row["ts"]),
            "open": float(row["open"]),
            "high": float(row["high"]),
            "low": float(row["low"]),
            "close": float(row["close"]),
            "volume": float(row["volume"]),
        }
        for row in bars.iter_rows(named=True)
    ]
    payload = MarketBarsData(
        rows=[MarketBar(**row) for row in rows],
        count=len(rows),
        source=meta.get("source"),
        start=meta.get("start"),
        end=meta.get("end"),
    )
    return ApiResponse(data=payload)


@app.get("/market/footprint", response_model=ApiResponse[FootprintData])
def market_footprint(
    symbol: str,
    ts: int,
    tf: str = "5m",
    bin_size: float = 25.0,
    imbalance_threshold: float = 0.6,
    min_volume: float = 0.0,
) -> ApiResponse[FootprintData]:
    settings = load_settings()

    try:
        tf_ms = parse_tf_to_ms(tf)
    except ValueError:
        tf_ms = 300_000

    candle_start_ms = ts * 1000
    candle_end_ms = candle_start_ms + tf_ms
    candle_start = datetime.fromtimestamp(candle_start_ms / 1000, tz=timezone.utc)
    candle_end = datetime.fromtimestamp(candle_end_ms / 1000, tz=timezone.utc)

    bars, bar = None, None
    try:
        bars, _ = load_market_bars(
            settings.cache_root,
            settings.lake_root,
            symbol,
            tf,
            candle_start.isoformat(),
            candle_end.isoformat(),
        )
        if bars.height > 0:
            bar = bars.row(0, named=True)
    except Exception:
        bar = None

    trades_df = pl.DataFrame()
    source = None
    for dataset in ("trades", "aggTrades"):
        lf = scan_lake_ts(
            settings.lake_root,
            dataset,
            symbol,
            candle_start,
            candle_end,
        )
        if lf is None:
            continue
        df = lf.collect()
        if not df.is_empty():
            trades_df = df
            source = dataset
            break

    if trades_df.is_empty():
        summary = {}
        if bar is not None:
            summary = {
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
                "volume": float(bar.get("volume", 0.0)),
            }
        payload = FootprintData(
            bins=[],
            summary=FootprintSummary(**summary),
            candle_ts=ts,
            bin_size=bin_size,
            source=source or "bars",
            message="No trades available for this candle.",
        )
        return ApiResponse(data=payload)

    prices = trades_df["price"].to_list()
    qtys = trades_df["qty"].to_list()
    if "side" in trades_df.columns:
        sides = [1 if float(side) > 0 else -1 for side in trades_df["side"].to_list()]
    elif "is_buyer_maker" in trades_df.columns:
        sides = [-1 if bool(side) else 1 for side in trades_df["is_buyer_maker"].to_list()]
    else:
        sides = [1 for _ in prices]

    if bar is not None:
        price_min = float(bar["low"])
        price_max = float(bar["high"])
    else:
        price_min = min(prices)
        price_max = max(prices)

    bin_start = math.floor(price_min / bin_size) * bin_size
    bin_end = math.floor(price_max / bin_size) * bin_size
    if bin_end < price_max:
        bin_end += bin_size

    bin_data: Dict[float, Dict[str, float]] = {}
    price = bin_start
    while price <= bin_end:
        bin_data[price] = {"buy": 0.0, "sell": 0.0}
        price += bin_size

    for price, qty, side in zip(prices, qtys, sides):
        bin_price = math.floor(price / bin_size) * bin_size
        if bin_price not in bin_data:
            bin_data[bin_price] = {"buy": 0.0, "sell": 0.0}
        if side > 0:
            bin_data[bin_price]["buy"] += qty
        else:
            bin_data[bin_price]["sell"] += qty

    bins = []
    for price in sorted(bin_data.keys()):
        buy_vol = bin_data[price]["buy"]
        sell_vol = bin_data[price]["sell"]
        total = buy_vol + sell_vol
        delta = buy_vol - sell_vol
        imbalance = ""
        if total >= min_volume:
            ratio = abs(delta) / total if total > 0 else 0.0
            if ratio >= imbalance_threshold:
                imbalance = "buy" if delta > 0 else "sell"
        bins.append(
            {
                "price": round(price, 2),
                "buy_vol": round(buy_vol, 4),
                "sell_vol": round(sell_vol, 4),
                "total": round(total, 4),
                "delta": round(delta, 4),
                "imbalance": imbalance,
            }
        )

    total_buy = sum(b["buy_vol"] for b in bins)
    total_sell = sum(b["sell_vol"] for b in bins)
    summary = {
        "volume": round(sum(qtys), 4),
        "delta": round(total_buy - total_sell, 4),
        "buy_vol": round(total_buy, 4),
        "sell_vol": round(total_sell, 4),
        "trade_count": trades_df.height,
    }
    if bar is not None:
        summary.update(
            {
                "open": float(bar["open"]),
                "high": float(bar["high"]),
                "low": float(bar["low"]),
                "close": float(bar["close"]),
            }
        )

    payload = FootprintData(
        bins=[FootprintBin(**row) for row in bins],
        summary=FootprintSummary(**summary),
        candle_ts=ts,
        bin_size=bin_size,
        source=source or "trades",
    )
    return ApiResponse(data=payload)



def _asof_price(bars: pl.DataFrame, ts: int) -> float:
    if bars.is_empty():
        return 0.0
    ts_array = bars.get_column("bar_ts").to_numpy()
    idx = int((ts_array <= ts).sum() - 1)
    idx = max(idx, 0)
    return float(bars.get_column("close")[idx])


def _build_orders(bars: pl.DataFrame, qty: float, tf_ms: int, timing: str) -> List[Order]:
    if bars.is_empty():
        return []
    bars = bars.sort("bar_ts")
    ts = bars.get_column("bar_ts").to_list()
    if len(ts) == 1:
        entry_ts = int(ts[0])
        exit_ts = int(ts[0])
    elif timing == "next_open":
        entry_ts = int(ts[1])
        exit_ts = int(ts[-1])
    else:
        entry_ts = int(ts[0] + tf_ms - 1)
        exit_ts = int(ts[-1] + tf_ms - 1)
    return [Order(ts=entry_ts, side=1, qty=qty), Order(ts=exit_ts, side=-1, qty=qty)]


def _fills_from_price(
    orders: List[Order],
    bars: pl.DataFrame,
    fees_bps: float,
    slippage_model: str,
    slippage_bps: float,
) -> List[TradeFill]:
    fills: List[TradeFill] = []
    for order in orders:
        px = _asof_price(bars, order.ts)
        if px <= 0:
            continue
        if slippage_model == "bps" and slippage_bps > 0:
            slip = slippage_bps / 10_000.0
            px = px * (1 + slip if order.side > 0 else 1 - slip)
        fee = px * order.qty * fees_bps / 10_000.0
        fills.append(
            TradeFill(
                ts=order.ts,
                side=order.side,
                qty=order.qty,
                price=px,
                fee=fee,
                levels_used=0,
            )
        )
    return fills


def _equity_and_positions(
    bars: pl.DataFrame, fills: List[TradeFill]
) -> tuple[pl.DataFrame, pl.DataFrame]:
    bars = bars.sort("bar_ts")
    fills_sorted = sorted(fills, key=lambda f: f.ts)
    position = 0.0
    avg_price = 0.0
    cash = 0.0
    equity_rows = []
    position_rows = []
    fill_idx = 0
    for row in bars.iter_rows(named=True):
        ts = int(row["bar_ts"])
        while fill_idx < len(fills_sorted) and fills_sorted[fill_idx].ts <= ts:
            fill = fills_sorted[fill_idx]
            new_position = position + fill.side * fill.qty
            if position == 0 or (position > 0 and fill.side > 0) or (position < 0 and fill.side < 0):
                total_qty = abs(position) + fill.qty
                avg_price = (
                    (abs(position) * avg_price) + (fill.qty * fill.price)
                ) / max(total_qty, 1e-9)
            elif new_position == 0:
                avg_price = 0.0
            position = new_position
            cash -= fill.side * fill.qty * fill.price
            cash -= fill.fee
            fill_idx += 1
        equity = cash + position * float(row["close"])
        equity_rows.append((ts, equity))
        unrealized = (float(row["close"]) - avg_price) * position if position != 0 else 0.0
        position_rows.append((ts, position, avg_price, unrealized))
    equity_df = pl.DataFrame(equity_rows, schema=["ts", "equity"])
    running_max = equity_df.get_column("equity").cum_max()
    drawdown = (equity_df.get_column("equity") - running_max) / running_max
    equity_df = equity_df.with_columns(drawdown.alias("drawdown"))
    positions_df = pl.DataFrame(position_rows, schema=["ts", "position_qty", "avg_price", "unrealized_pnl"])
    return equity_df, positions_df


def _trades_from_fills(fills: List[TradeFill]) -> List[Dict[str, object]]:
    trades = []
    open_fill: Optional[TradeFill] = None
    for fill in sorted(fills, key=lambda f: f.ts):
        if open_fill is None:
            open_fill = fill
            continue
        entry = open_fill
        exit_fill = fill
        side = "long" if entry.side > 0 else "short"
        direction = 1 if side == "long" else -1
        pnl = (exit_fill.price - entry.price) * entry.qty * direction
        pnl -= entry.fee + exit_fill.fee
        trades.append(
            {
                "ts_entry": entry.ts,
                "ts_exit": exit_fill.ts,
                "side": side,
                "qty": entry.qty,
                "entry_price": entry.price,
                "exit_price": exit_fill.price,
                "pnl": pnl,
                "reason": "strategy",
            }
        )
        open_fill = None
    return trades


def _df_rows(df: pl.DataFrame) -> List[Dict[str, object]]:
    rows = []
    for row in df.iter_rows(named=True):
        out = {}
        for key, value in row.items():
            if isinstance(value, bool):
                out[key] = bool(value)
            elif isinstance(value, int):
                out[key] = int(value)
            elif isinstance(value, float):
                out[key] = float(value)
            elif hasattr(value, 'item'):
                out[key] = value.item()
            else:
                out[key] = value
        rows.append(out)
    return rows


def _rows_from_data(data: object) -> List[Dict[str, object]]:
    if isinstance(data, pl.DataFrame):
        return _df_rows(data)
    if isinstance(data, list):
        return data
    return []


def _build_blotter_from_fills(
    fills: List[TradeFill], trades: List[Dict[str, object]]
) -> List[Dict[str, object]]:
    pnl_by_exit: Dict[int, List[float]] = {}
    for trade in trades:
        exit_ts = int(trade.get("ts_exit", 0))
        pnl_by_exit.setdefault(exit_ts, []).append(float(trade.get("pnl", 0.0)))
    position = 0.0
    rows: List[Dict[str, object]] = []
    for fill in sorted(fills, key=lambda f: f.ts):
        position += fill.side * fill.qty
        pnl = None
        if fill.ts in pnl_by_exit and pnl_by_exit[fill.ts]:
            pnl = pnl_by_exit[fill.ts].pop(0)
        rows.append(
            {
                "ts": int(fill.ts),
                "side": "BUY" if fill.side > 0 else "SELL",
                "qty": float(fill.qty),
                "price": float(fill.price),
                "fee": float(fill.fee),
                "pnl": pnl,
                "position": float(position),
                "levels_used": int(fill.levels_used),
                "status": "filled",
            }
        )
    return rows


def _build_blotter_from_trades(trades: List[Dict[str, object]]) -> List[Dict[str, object]]:
    rows: List[Dict[str, object]] = []
    position = 0.0
    for idx, trade in enumerate(sorted(trades, key=lambda t: t.get("entry_ts", 0))):
        side = trade.get("side", "long")
        qty = float(trade.get("qty", 0.0))
        entry = float(trade.get("entry", trade.get("entry_price", 0.0)))
        exit_price = float(trade.get("exit", trade.get("exit_price", 0.0)))
        fees = float(trade.get("fees", 0.0))
        entry_fee = fees * 0.5
        exit_fee = fees - entry_fee
        entry_ts = int(trade.get("entry_ts", trade.get("ts_entry", 0)))
        exit_ts = int(trade.get("exit_ts", trade.get("ts_exit", entry_ts)))
        pnl = float(trade.get("pnl", 0.0))

        if side == "short":
            entry_side = "SELL"
            exit_side = "BUY"
            position -= qty
        else:
            entry_side = "BUY"
            exit_side = "SELL"
            position += qty

        rows.append(
            {
                "ts": entry_ts,
                "side": entry_side,
                "qty": qty,
                "price": entry,
                "fee": entry_fee,
                "pnl": None,
                "position": position,
                "status": "filled",
                "trade_id": f"trade-{idx + 1}",
            }
        )

        if side == "short":
            position += qty
        else:
            position -= qty

        rows.append(
            {
                "ts": exit_ts,
                "side": exit_side,
                "qty": qty,
                "price": exit_price,
                "fee": exit_fee,
                "pnl": pnl,
                "position": position,
                "status": "filled",
                "trade_id": f"trade-{idx + 1}",
            }
        )
    return rows


def _build_positions_from_trades(
    bars: pl.DataFrame, trades: List[Dict[str, object]]
) -> List[Dict[str, object]]:
    if bars.is_empty():
        return []
    trades_sorted = sorted(trades, key=lambda t: t.get("entry_ts", 0))
    trade_idx = 0
    rows = []
    for row in bars.sort("bar_ts").iter_rows(named=True):
        ts = int(row["bar_ts"])
        position = 0.0
        avg_price = 0.0
        while trade_idx < len(trades_sorted) and ts > trades_sorted[trade_idx].get(
            "exit_ts", 0
        ):
            trade_idx += 1
        if trade_idx < len(trades_sorted):
            trade = trades_sorted[trade_idx]
            entry_ts = int(trade.get("entry_ts", 0))
            exit_ts = int(trade.get("exit_ts", entry_ts))
            if entry_ts <= ts <= exit_ts:
                qty = float(trade.get("qty", 0.0))
                entry = float(trade.get("entry", trade.get("entry_price", 0.0)))
                if trade.get("side") == "short":
                    position = -qty
                else:
                    position = qty
                avg_price = entry
        close = float(row.get("close", 0.0))
        unrealized = (close - avg_price) * position if position != 0 else 0.0
        rows.append(
            {
                "ts": ts,
                "position_qty": position,
                "avg_price": avg_price,
                "unrealized_pnl": unrealized,
            }
        )
    return rows


@app.post("/runs", response_model=ApiResponse[RunResponse])
def create_run(request: RunRequest) -> ApiResponse[RunResponse]:
    settings = load_settings()
    if not request.start or not request.end:
        raise HTTPException(status_code=400, detail="start/end are required")
    if request.slippage_model not in {"depth", "none", "bps"}:
        raise HTTPException(status_code=400, detail="Invalid slippage_model")
    if request.execution_timing not in {"next_open", "same_close"}:
        raise HTTPException(status_code=400, detail="Invalid execution_timing")
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.symbol,
        request.tf,
        request.start,
        request.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found. Build bars cache or ingest indexPriceKlines.")
    bars_df = bars_df.rename({"ts": "bar_ts"})
    tf_ms = parse_tf_to_ms(request.tf)
    orders = _build_orders(bars_df, qty=1.0, tf_ms=tf_ms, timing=request.execution_timing)
    fills: List[TradeFill]
    fill_method = "price"  # Track which method was used
    if request.slippage_model == "depth":
        book_lf = scan_lake_ts(
            settings.lake_root,
            "bookDepth",
            request.symbol,
            request.start,
            request.end,
            columns=None,
        )
        if book_lf is not None:
            book_df = book_lf.collect()
            if not book_df.is_empty():
                fills = execute_orders(
                    orders,
                    book_df,
                    settings.depth_levels,
                    request.fees_bps,
                    use_rust=True,
                )
                fill_method = "depth"
            else:
                # Fallback to price-based fills when bookDepth is empty
                logger.warning(
                    "bookDepth data empty for range, falling back to price-based slippage"
                )
                fills = _fills_from_price(
                    orders,
                    bars_df,
                    request.fees_bps,
                    "bps",  # Use bps as fallback
                    request.slippage_bps,
                )
        else:
            # Fallback to price-based fills when bookDepth is unavailable
            logger.warning(
                "bookDepth data not found for range, falling back to price-based slippage"
            )
            fills = _fills_from_price(
                orders,
                bars_df,
                request.fees_bps,
                "bps",  # Use bps as fallback
                request.slippage_bps,
            )
    else:
        fills = _fills_from_price(
            orders,
            bars_df,
            request.fees_bps,
            request.slippage_model,
            request.slippage_bps,
        )
    equity_df, positions_df = _equity_and_positions(bars_df, fills)
    trades = _trades_from_fills(fills)
    metrics = compute_metrics(equity_df, trades, positions_df, tf_ms)
    run_id = f"RUN-{uuid.uuid4().hex[:8]}"
    blotter = _build_blotter_from_fills(fills, trades)
    RUNS[run_id] = {
        "equity": equity_df,
        "positions": positions_df,
        "trades": trades,
        "metrics": metrics,
        "blotter": blotter,
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
    }
    return ApiResponse(data=RunResponse(run_id=run_id))


@app.get("/runs/{run_id}/metrics", response_model=ApiResponse[Dict[str, Any]])
def run_metrics(run_id: str) -> ApiResponse[Dict[str, Any]]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return ApiResponse(data=run["metrics"])


@app.get("/runs/{run_id}/equity", response_model=ApiResponse[EquityData])
def run_equity(run_id: str) -> ApiResponse[EquityData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    rows = _rows_from_data(run.get("equity"))
    payload = EquityData(rows=[EquityPoint(**row) for row in rows])
    return ApiResponse(data=payload)


@app.get("/runs/{run_id}/blotter", response_model=ApiResponse[BlotterData])
def run_blotter(run_id: str) -> ApiResponse[BlotterData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    blotter = run.get("blotter")
    if blotter is None:
        blotter = _build_blotter_from_trades(run.get("trades", []))
    payload = BlotterData(rows=[BlotterRow(**row) for row in blotter])
    return ApiResponse(data=payload)


@app.get("/runs/{run_id}/trades", response_model=ApiResponse[TradesData])
def run_trades(run_id: str) -> ApiResponse[TradesData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = TradesData(rows=[TradeRow(**row) for row in run["trades"]])
    return ApiResponse(data=payload)


@app.get("/runs/{run_id}/positions", response_model=ApiResponse[PositionsData])
def run_positions(run_id: str) -> ApiResponse[PositionsData]:
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    rows = _rows_from_data(run.get("positions"))
    payload = PositionsData(rows=[PositionRow(**row) for row in rows])
    return ApiResponse(data=payload)


@app.get("/runs/status", response_model=ApiResponse[RunStatusData])
def run_status() -> ApiResponse[RunStatusData]:
    last_id = next(reversed(RUNS), None) if RUNS else None
    payload = RunStatusData(active=False, id=last_id, progress=0, events_per_sec=0)
    return ApiResponse(data=payload)


@app.post("/api/optimize/grid", response_model=ApiResponse[OptimizationResponse])
def optimize_grid(request: OptimizationRequest) -> ApiResponse[OptimizationResponse]:
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for optimization")

    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    settings = load_settings()
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.dataset.symbol,
        request.dataset.timeframe,
        request.dataset.start,
        request.dataset.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found for optimization range")

    timestamps = bars_df.get_column("ts").to_list() if "ts" in bars_df.columns else []
    closes = bars_df.get_column("close").to_list() if "close" in bars_df.columns else []
    if not timestamps or not closes:
        raise HTTPException(status_code=400, detail="Bars missing required columns")

    engine_mode = normalize_engine_mode(request.engine_mode)
    ma_cache = None
    if engine_mode == "fast":
        periods = collect_ma_periods(param_names, param_values)
        ma_cache = prepare_ma_cache(closes, periods)

    max_workers = max(1, (os.cpu_count() or 2) - 1)
    runs: List[Dict[str, Any]] = []
    metric_key = request.metric
    direction = METRIC_DIRECTIONS.get(metric_key, "max")
    best_row: Optional[Dict[str, Any]] = None

    for row in iter_grid_rows(
        param_names,
        param_values,
        timestamps,
        closes,
        ma_cache,
        engine_mode,
        request.fees_bps,
        max_workers,
    ):
        runs.append(row)
        metric_value = row.get(metric_key)
        if metric_value is None:
            continue
        if best_row is None:
            best_row = row
            continue
        best_value = best_row.get(metric_key)
        if best_value is None:
            best_row = row
            continue
        if direction == "min" and metric_value < best_value:
            best_row = row
        if direction != "min" and metric_value > best_value:
            best_row = row

    surface = None
    axis_x = request.axis.x if request.axis else None
    axis_y = request.axis.y if request.axis else None
    if request.include_surface and axis_x and axis_y and axis_x != axis_y:
        x_values = next((param.values for param in request.params if param.name == axis_x), None)
        y_values = next((param.values for param in request.params if param.name == axis_y), None)
        if x_values and y_values:
            surface_data = build_surface(
                runs, axis_x, axis_y, metric_key, x_values, y_values
            )
            surface = OptimizationSurface(**surface_data)

    payload = OptimizationResponse(runs=runs, best=best_row, surface=surface)
    return ApiResponse(data=payload)


def _optimize_grid_stream_impl(request: OptimizationRequest) -> StreamingResponse:
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for optimization")

    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    total = 1
    for values in param_values:
        total *= len(values)

    settings = load_settings()
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.dataset.symbol,
        request.dataset.timeframe,
        request.dataset.start,
        request.dataset.end,
    )
    if bars_df.is_empty():
        raise HTTPException(status_code=404, detail="Bars not found for optimization range")

    timestamps = bars_df.get_column("ts").to_list() if "ts" in bars_df.columns else []
    closes = bars_df.get_column("close").to_list() if "close" in bars_df.columns else []
    if not timestamps or not closes:
        raise HTTPException(status_code=400, detail="Bars missing required columns")

    engine_mode = normalize_engine_mode(request.engine_mode)
    ma_cache = None
    if engine_mode == "fast":
        periods = collect_ma_periods(param_names, param_values)
        ma_cache = prepare_ma_cache(closes, periods)

    max_workers = max(1, (os.cpu_count() or 2) - 1)
    metric_key = request.metric
    chunk_size = 25

    def event_stream() -> Any:
        completed = 0
        best_row: Optional[Dict[str, Any]] = None

        yield json.dumps({"version": API_VERSION, "type": "meta", "total": total}, default=_json_default) + "\n"
        try:
            for batch in iter_grid_batches(
                param_names,
                param_values,
                timestamps,
                closes,
                ma_cache,
                engine_mode,
                request.fees_bps,
                metric_key,
                chunk_size,
                max_workers,
            ):
                completed = batch.completed
                best_row = batch.best
                payload = {
                    "version": API_VERSION,
                    "type": "batch",
                    "runs": batch.runs,
                    "completed": batch.completed,
                    "total": batch.total,
                    "progress": batch.progress,
                    "best": batch.best,
                }
                yield json.dumps(payload, default=_json_default) + "\n"

            yield json.dumps(
                {
                    "version": API_VERSION,
                    "type": "complete",
                    "best": best_row,
                    "completed": completed,
                    "total": total,
                },
                default=_json_default,
            ) + "\n"
        except Exception as exc:
            yield json.dumps(
                {"version": API_VERSION, "type": "error", "message": str(exc)},
                default=_json_default,
            ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.api_route("/api/optimize/grid/stream", methods=["POST", "GET"])
async def optimize_grid_stream(request: Request) -> StreamingResponse:
    data: Optional[Dict[str, Any]] = None
    if request.method == "POST":
        try:
            data = await request.json()
        except Exception:
            data = None
    if data is None:
        raw = request.query_params.get("request")
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="Invalid optimization request payload")
    if data is None:
        raise HTTPException(status_code=400, detail="Optimization request missing")
    try:
        parsed = OptimizationRequest.model_validate(data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _optimize_grid_stream_impl(parsed)


def _replay_sweep_impl(request: ReplaySweepRequest) -> StreamingResponse:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay sweep only supports python strategies")
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for sweep")

    sweep_id = f"SWEEP-{uuid.uuid4().hex[:8]}"
    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    total = 1
    for values in param_values:
        total *= len(values)

    settings = load_settings()
    max_combos = int(os.getenv("BMXBT_SWEEP_MAX_COMBOS", "20000"))
    if total > max_combos:
        raise HTTPException(
            status_code=400,
            detail=f"Sweep too large ({total} combos). Max allowed is {max_combos}.",
        )
    start_dt, end_dt = parse_datetime_range(request.dataset.start, request.dataset.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    stats = estimate_event_counts(settings, request.dataset.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else None
    metric_key = request.metric
    direction = METRIC_DIRECTIONS.get(metric_key, "max")
    max_workers = max(1, (os.cpu_count() or 2) - 1)
    batch_size = 10
    top_k = int(os.getenv("BMXBT_SWEEP_TOPK", "10"))
    run_dir = settings.data_root / "runs" / sweep_id
    run_dir.mkdir(parents=True, exist_ok=True)
    results_path = run_dir / "sweep_results.parquet"
    topk_path = run_dir / "topK" / "topk.json"
    uses_events = _strategy_needs_event_callbacks(request.strategy_source)
    sweep_mode = (request.mode or "auto").lower()
    use_bar_sweep = sweep_mode in {"auto", "bars", "bar", "fast"} and not uses_events

    bars_rows: Optional[List[Dict[str, Any]]] = None
    if use_bar_sweep:
        bars_df, _ = load_market_bars(
            settings.cache_root,
            settings.lake_root,
            request.dataset.symbol,
            request.dataset.timeframe,
            request.dataset.start,
            request.dataset.end,
        )
        if bars_df.is_empty():
            logger.info("replay_sweep_bar_fallback symbol=%s tf=%s", request.dataset.symbol, request.dataset.timeframe)
            use_bar_sweep = False
        else:
            bars_rows = bars_df.sort("ts").to_dicts()

    class _BarOrdersAPI:
        def __init__(self) -> None:
            self._orders: List[Dict[str, Any]] = []

        def buy_market(self, qty: float) -> None:
            self._orders.append({"side": "buy", "qty": qty, "type": "market"})

        def sell_market(self, qty: float) -> None:
            self._orders.append({"side": "sell", "qty": qty, "type": "market"})

        def buy_limit(self, qty: float, price: float) -> None:
            self._orders.append({"side": "buy", "qty": qty, "type": "limit", "price": price})

        def sell_limit(self, qty: float, price: float) -> None:
            self._orders.append({"side": "sell", "qty": qty, "type": "limit", "price": price})

        def drain(self) -> List[Dict[str, Any]]:
            orders = self._orders
            self._orders = []
            return orders

    def _normalize_orders(result: Any, orders_api: _BarOrdersAPI) -> List[Dict[str, Any]]:
        orders: List[Dict[str, Any]] = []
        if isinstance(result, dict):
            orders.append(result)
        elif isinstance(result, list):
            orders.extend([item for item in result if isinstance(item, dict)])
        orders.extend(orders_api.drain())
        return orders

    def _apply_bar_orders(
        orders: List[Dict[str, Any]],
        ts: int,
        price: float,
        portfolio: PortfolioState,
        recorder: ReplayRecorder,
    ) -> None:
        for order in orders:
            side_raw = str(order.get("side", "")).lower()
            if side_raw in {"buy", "long", "1"}:
                side = 1
            elif side_raw in {"sell", "short", "-1"}:
                side = -1
            else:
                continue
            qty = float(order.get("qty", 0))
            if qty <= 0:
                continue
            order_type = str(order.get("type", "market")).lower()
            fill_price = price
            if order_type == "limit" and order.get("price") is not None:
                fill_price = float(order.get("price"))
            fee = fill_price * qty * request.fees_bps / 10_000.0
            fill = Fill(
                order_id="bar",
                ts=ts,
                side=side,
                qty=qty,
                price=fill_price,
                fee=fee,
                liquidity="taker",
            )
            update = portfolio.apply_fill(fill)
            recorder.record_fill(ts, "BUY" if side > 0 else "SELL", qty, fill_price, fee, update["pnl"], update["position"])

    def run_combo_bar(idx: int, values: List[Any]) -> Dict[str, Any]:
        if bars_rows is None:
            return {"combo_id": idx, "error": "Bars not loaded"}
        params = dict(zip(param_names, values))
        strategy = load_python_strategy(request.strategy_source, params)
        portfolio = PortfolioState(cash=100_000.0)
        recorder = ReplayRecorder(max_equity_points=2000)
        market = MarketState(ts=start_ms)
        orders_api = _BarOrdersAPI()
        bars_history: List[Dict[str, Any]] = []
        for bar in bars_rows:
            ts = int(bar.get("ts", 0))
            close = float(bar.get("close", 0.0))
            market.ts = ts
            market.last_price = close
            bars_history.append(bar)
            result = strategy.handle_bar(bar, market, portfolio, orders_api, bars_history)
            orders = _normalize_orders(result, orders_api)
            if orders:
                _apply_bar_orders(orders, ts, close, portfolio, recorder)
            equity = portfolio.mark(close)
            recorder.record_equity(ts, equity)
            recorder.record_position(ts, portfolio.position.qty, portfolio.position.avg_price, portfolio.position.unrealized_pnl)

        equity_rows = recorder.equity_points
        _compute_drawdowns(equity_rows)
        trades = build_trades_from_fills(recorder.fills)
        tf_ms = parse_tf_to_ms(request.dataset.timeframe)
        metrics = compute_replay_metrics(equity_rows, trades, recorder.positions, tf_ms)
        row = {"combo_id": idx, "params": params}
        row.update(params)
        row.update(metrics)
        return row

    def run_combo(idx: int, values: List[Any]) -> Dict[str, Any]:
        if use_bar_sweep:
            return run_combo_bar(idx, values)
        params = dict(zip(param_names, values))
        config = ReplayConfig(
            symbol=request.dataset.symbol,
            start_ts=start_ms,
            end_ts=end_ms,
            depth_levels=settings.depth_levels,
            fees_bps=request.fees_bps,
            maker_fee_bps=request.maker_fee_bps,
            taker_fee_bps=request.taker_fee_bps,
            fill_model=_parse_fill_model(request.fill_model),
            market_fill=_parse_market_fill(request.market_fill),
            slippage_bps=request.slippage_bps,
            queue_alpha=request.queue_alpha,
            latency_ms=request.latency_ms,
            seed=request.seed,
            deterministic=request.deterministic,
            bar_interval_ms=bar_interval_ms,
            max_equity_points=2000,
        )
        strategy = load_python_strategy(request.strategy_source, params)
        trades_iter = iter_trade_events(settings, request.dataset.symbol, start_ms, end_ms)
        snapshots_iter = iter_snapshot_events(settings, request.dataset.symbol, start_ms, end_ms)
        engine = MarketReplayEngine(config, trades_iter, snapshots_iter, stats=stats, strategy=strategy)
        result = engine.run()
        metrics = result.metrics
        row = {"combo_id": idx, "params": params}
        row.update(params)
        row.update(metrics)
        return row

    def event_stream() -> Iterable[str]:
        completed = 0
        best_row: Optional[Dict[str, Any]] = None
        all_rows: List[Dict[str, Any]] = []
        top_rows: List[Dict[str, Any]] = []
        start_wall = time.time()
        last_heartbeat = start_wall
        combo_timeout_s = float(os.getenv("BMXBT_SWEEP_COMBO_TIMEOUT_S", "600"))
        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "meta",
                "run_id": sweep_id,
                "total": total,
                "events_total": stats.trades + stats.snapshots,
            },
            default=_json_default,
        ) + "\n"

        executor = concurrent.futures.ThreadPoolExecutor(max_workers=max_workers)
        futures: Dict[concurrent.futures.Future, tuple[int, float]] = {}
        combo_iter = iter(enumerate(itertools.product(*param_values)))
        exhausted = False
        try:
            while not exhausted or futures:
                while not exhausted and len(futures) < max_workers:
                    try:
                        combo_idx, values = next(combo_iter)
                    except StopIteration:
                        exhausted = True
                        break
                    futures[executor.submit(run_combo, combo_idx, list(values))] = (combo_idx, time.time())

                done, _ = concurrent.futures.wait(
                    futures.keys(), timeout=1.0, return_when=concurrent.futures.FIRST_COMPLETED
                )
                now = time.time()
                batch: List[Dict[str, Any]] = []

                if done:
                    for fut in done:
                        futures.pop(fut, None)
                        try:
                            row = fut.result()
                            all_rows.append(row)
                            top_rows.append(row)
                            if len(top_rows) > max(top_k * 2, top_k):
                                missing = float("inf") if direction == "min" else float("-inf")
                                top_rows = sorted(
                                    top_rows,
                                    key=lambda r: r.get(metric_key, missing),
                                    reverse=(direction != "min"),
                                )[:top_k]
                            batch.append(row)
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
                        except Exception as exc:
                            batch.append({"combo_id": -1, "error": str(exc)})
                            completed += 1

                if combo_timeout_s > 0 and futures:
                    timed_out = [
                        (fut, meta)
                        for fut, meta in futures.items()
                        if now - meta[1] > combo_timeout_s
                    ]
                    for fut, (combo_idx, _) in timed_out:
                        fut.cancel()
                        futures.pop(fut, None)
                        batch.append({"combo_id": combo_idx, "error": f"timeout>{int(combo_timeout_s)}s"})
                        completed += 1

                if batch:
                    yield json.dumps(
                        {
                            "version": API_VERSION,
                            "type": "batch",
                            "run_id": sweep_id,
                            "runs": batch,
                            "completed": completed,
                            "total": total,
                            "progress": round((completed / total) * 100, 2) if total else 0.0,
                            "best": best_row,
                        },
                        default=_json_default,
                    ) + "\n"

                if now - last_heartbeat >= 1.0:
                    yield json.dumps(
                        {
                            "version": API_VERSION,
                            "type": "heartbeat",
                            "run_id": sweep_id,
                            "completed": completed,
                            "total": total,
                            "progress": round((completed / total) * 100, 2) if total else 0.0,
                            "active": len(futures),
                            "elapsed_s": round(now - start_wall, 2),
                        },
                        default=_json_default,
                    ) + "\n"
                    last_heartbeat = now
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        try:
            if all_rows:
                pl.DataFrame(all_rows).write_parquet(results_path)
            if top_rows:
                topk_path.parent.mkdir(parents=True, exist_ok=True)
                topk_path.write_text(json.dumps(top_rows, indent=2), encoding="utf-8")
        except Exception:
            pass

        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "complete",
                "run_id": sweep_id,
                "best": best_row,
                "completed": completed,
                "total": total,
            },
            default=_json_default,
        ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.api_route("/sweep/run", methods=["POST", "GET"])
async def replay_sweep(request: Request) -> StreamingResponse:
    data: Optional[Dict[str, Any]] = None
    if request.method == "POST":
        try:
            data = await request.json()
        except Exception:
            data = None
    if data is None:
        raw = request.query_params.get("request")
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                raise HTTPException(status_code=400, detail="Invalid replay sweep payload")
    if data is None:
        raise HTTPException(status_code=400, detail="Replay sweep request missing")
    try:
        parsed = ReplaySweepRequest.model_validate(data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return _replay_sweep_impl(parsed)


class OptimizationRunRequest(BaseModel):
    strategy_source: str
    language: str
    dataset: OptimizationDataset
    params: Dict[str, Any]
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_bps: float = Field(default=0.0, ge=0)
    engine_mode: str = Field(default="full")
    position_mode: str = Field(default="net")


@app.post("/api/optimize/run", response_model=ApiResponse[OptimizationRunData])
def optimize_run(request: OptimizationRunRequest) -> ApiResponse[OptimizationRunData]:
    allowed_fields = set(StrategyRunRequest.model_fields.keys())
    payload = {
        "symbol": request.dataset.symbol,
        "start": request.dataset.start,
        "end": request.dataset.end,
        "tf": request.dataset.timeframe,
        "fees_bps": request.fees_bps,
        "slippage_bps": request.slippage_bps,
        "engine_mode": request.engine_mode,
        "strategy_name": "ma_crossover",
        "allow_short": request.position_mode == "net",
    }
    for name, value in request.params.items():
        if name in allowed_fields:
            payload[name] = cast_param_value(name, value)
    run_req = StrategyRunRequest(**payload)
    response = run_strategy(run_req)
    run_data = response.data
    payload = OptimizationRunData(
        run_id=run_data.run_id,
        metrics=run_data.metrics,
    )
    return ApiResponse(data=payload)


@app.post("/runs/sweep", response_model=ApiResponse[SweepResponse])
def run_sweep(request: SweepRequest) -> ApiResponse[SweepResponse]:
    params = list(request.param_grid.items())
    if len(params) < 2:
        raise HTTPException(status_code=400, detail="Provide at least 2 parameters for sweep")
    (name_a, vals_a), (name_b, vals_b) = params[:2]
    runs = []
    best_sharpe = None
    best_pnl = None
    best_sharpe_val = -1e9
    best_pnl_val = -1e9
    best_summary: Optional[Dict[str, object]] = None
    for a in vals_a:
        for b in vals_b:
            payload = {
                "symbol": request.symbol,
                "start": request.start,
                "end": request.end,
                "tf": request.tf,
                "fees_bps": request.fees_bps,
                "slippage_bps": request.slippage_bps,
                "strategy_name": request.strategy_name,
                "fast_period": 20,
                "slow_period": 50,
                "use_ema": False,
                "allow_short": request.position_mode == "net",
            }
            for name, value in {name_a: a, name_b: b}.items():
                if name in payload:
                    payload[name] = cast_param_value(name, value)
            run_req = StrategyRunRequest(**payload)
            response = run_strategy(run_req)
            run_data = response.data
            run_id = run_data.run_id
            metrics = run_data.metrics
            sharpe = float(metrics.get("sharpe", 0.0))
            pnl = float(metrics.get("total_return", 0.0))
            max_drawdown = float(metrics.get("max_drawdown", 0.0))
            profit_factor = float(metrics.get("profit_factor", 0.0))
            win_rate = float(metrics.get("win_rate", 0.0))
            runs.append(
                {
                    "run_id": run_id,
                    name_a: a,
                    name_b: b,
                    "sharpe": sharpe,
                    "total_return": pnl,
                    "max_drawdown": max_drawdown,
                    "profit_factor": profit_factor,
                    "win_rate": win_rate,
                }
            )
            if sharpe > best_sharpe_val:
                best_sharpe_val = sharpe
                best_sharpe = run_id
            if pnl > best_pnl_val:
                best_pnl_val = pnl
                best_pnl = run_id
            if sharpe >= best_sharpe_val:
                best_summary = {
                    "run_id": run_id,
                    "params": {name_a: a, name_b: b},
                    "metrics": metrics,
                }
    payload = SweepResponse(
        runs=runs,
        best_by_sharpe=best_sharpe,
        best_by_pnl=best_pnl,
        best=best_summary,
    )
    return ApiResponse(data=payload)


@app.websocket("/ws/runs/{run_id}")
async def run_ws(ws: WebSocket, run_id: str) -> None:
    await ws.accept()
    if run_id not in RUNS:
        await ws.send_json(
            {"version": API_VERSION, "status": "error", "message": "Run not found"}
        )
        await ws.close()
        return
    await ws.send_json(
        {
            "version": API_VERSION,
            "status": "completed",
            "progress": 100,
            "eventsPerSec": 0,
        }
    )
    await ws.close()


class StreamingRunRequest(BaseModel):
    """Request for event-driven streaming backtest"""
    symbol: str
    start: str
    end: str
    strategy_type: str = Field(default="momentum")
    bar_interval: str = Field(default="1m")
    initial_capital: float = Field(default=100_000.0)
    fees_bps: float = Field(default=2.0, ge=0)
    # Strategy parameters
    lookback: int = Field(default=20, ge=1)
    threshold: float = Field(default=0.001, ge=0)


class ReplayRunRequest(BaseModel):
    symbol: str
    start: str
    end: str
    bar_interval: str = Field(default="1m")
    strategy_source: str = Field(default="")
    language: str = Field(default="python")
    mode: str = Field(default="replay")
    params: Dict[str, Any] = Field(default_factory=dict)
    fees_bps: float = Field(default=2.0, ge=0)
    maker_fee_bps: Optional[float] = Field(default=None, ge=0)
    taker_fee_bps: Optional[float] = Field(default=None, ge=0)
    fill_model: str = Field(default="conservative")
    market_fill: str = Field(default="depth")
    slippage_bps: float = Field(default=0.0, ge=0)
    queue_alpha: float = Field(default=0.6, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    seed: int = Field(default=42, ge=0)
    deterministic: bool = Field(default=True)
    max_equity_points: int = Field(default=2000, ge=100)
    progress_interval_ms: int = Field(default=200, ge=50)


class ReplayAbortRequest(BaseModel):
    run_id: str


class ReplayRunData(BaseModel):
    run_id: str


class ReplayResultsData(BaseModel):
    metrics: Dict[str, Any] = Field(default_factory=dict)
    equity: List[EquityPoint] = Field(default_factory=list)
    blotter: List[BlotterRow] = Field(default_factory=list)
    trades: List[TradeRow] = Field(default_factory=list)
    positions: List[PositionRow] = Field(default_factory=list)


class ReplaySweepParam(BaseModel):
    name: str
    values: List[Any]


class ReplaySweepRequest(BaseModel):
    strategy_source: str
    language: str
    dataset: OptimizationDataset
    params: List[ReplaySweepParam]
    metric: str = Field(default="sharpe")
    bar_interval: str = Field(default="1m")
    mode: str = Field(default="auto")
    fees_bps: float = Field(default=2.0, ge=0)
    maker_fee_bps: Optional[float] = Field(default=None, ge=0)
    taker_fee_bps: Optional[float] = Field(default=None, ge=0)
    fill_model: str = Field(default="conservative")
    market_fill: str = Field(default="depth")
    slippage_bps: float = Field(default=0.0, ge=0)
    queue_alpha: float = Field(default=0.6, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    seed: int = Field(default=42, ge=0)
    deterministic: bool = Field(default=True)


@app.post("/runs/streaming", response_model=ApiResponse[StreamingRunData])
def create_streaming_run(request: StreamingRunRequest) -> ApiResponse[StreamingRunData]:
    """
    Run an event-driven streaming backtest.
    
    This uses tick-by-tick replay of historical trades, simulating
    realistic order execution with proper causality (no look-ahead bias).
    """
    from bmxbt.backtest.streaming_engine import (
        StreamingEngine,
        SimpleMomentumStrategy,
        run_streaming_backtest
    )
    
    # Create strategy instance
    if request.strategy_type == "momentum":
        strategy = SimpleMomentumStrategy(
            lookback=request.lookback,
            threshold=request.threshold
        )
    else:
        raise HTTPException(status_code=400, detail=f"Unknown strategy type: {request.strategy_type}")
    
    try:
        results = run_streaming_backtest(
            symbol=request.symbol,
            start=request.start,
            end=request.end,
            strategy=strategy,
            bar_interval=request.bar_interval,
            initial_capital=request.initial_capital,
            fees_bps=request.fees_bps,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Streaming backtest failed: {exc}")
    
    # Store run for later retrieval
    run_id = f"STREAM-{uuid.uuid4().hex[:8]}"
    RUNS[run_id] = {
        "type": "streaming",
        "equity": results.get("equity_history", []),
        "trades": results.get("trade_history", []),
        "metrics": {
            "initial_capital": results.get("initial_capital", 0),
            "final_equity": results.get("final_equity", 0),
            "total_pnl": results.get("total_pnl", 0),
            "total_return": results.get("total_return_pct", 0),
            "max_drawdown": results.get("max_drawdown_pct", 0),
            "sharpe": results.get("sharpe_ratio", 0),
            "trade_count": results.get("trade_count", 0),
            "events_processed": results.get("events_processed", 0),
        },
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
    }
    
    payload = StreamingRunData(
        run_id=run_id,
        mode="streaming",
        events_processed=int(results.get("events_processed", 0)),
        trades_processed=int(results.get("trades_processed", 0)),
        metrics=RUNS[run_id]["metrics"],
    )
    return ApiResponse(data=payload)


@app.get("/runs/streaming/{run_id}/equity", response_model=ApiResponse[EquityData])
def streaming_run_equity(run_id: str) -> ApiResponse[EquityData]:
    """Get equity history for a streaming run"""
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = EquityData(rows=[EquityPoint(**row) for row in run.get("equity", [])])
    return ApiResponse(data=payload)


@app.get("/runs/streaming/{run_id}/trades", response_model=ApiResponse[TradesData])
def streaming_run_trades(run_id: str) -> ApiResponse[TradesData]:
    """Get trade history for a streaming run"""
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = TradesData(rows=[TradeRow(**row) for row in run.get("trades", [])])
    return ApiResponse(data=payload)


def _parse_fill_model(value: str) -> FillModel:
    try:
        return FillModel(value)
    except Exception:
        return FillModel.CONSERVATIVE


def _parse_market_fill(value: str) -> MarketFillModel:
    try:
        return MarketFillModel(value)
    except Exception:
        return MarketFillModel.DEPTH


def _bar_replay_worker(run_id: str, request: ReplayRunRequest) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    run_dir = run_state.get("run_dir") or (settings.data_root / "runs" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    progress_path = run_state.get("progress_path") or (run_dir / "progress.json")
    run_state["progress_path"] = progress_path

    start_dt, end_dt = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    bar_interval = request.bar_interval or "1m"

    def write_progress(stage: str, processed: int, total: int, ts: int) -> None:
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": processed,
            "total_events_est": total,
            "pct": round((processed / total) * 100, 2) if total else 0.0,
            "ev_per_s": 0.0,
            "ts": ts,
        }
        _atomic_write_json(Path(progress_path), payload)
        run_state["events_processed"] = processed

    write_progress("bar_init", 0, 0, int(time.time() * 1000))

    try:
        bars_df, _ = load_market_bars(
            settings.cache_root,
            settings.lake_root,
            request.symbol,
            bar_interval,
            request.start,
            request.end,
        )
    except Exception as exc:
        run_state["status"] = "error"
        run_state["error"] = f"Failed to load bars: {exc}"
        write_progress("error", 0, 0, int(time.time() * 1000))
        return

    if bars_df.is_empty():
        run_state["status"] = "error"
        run_state["error"] = "No bars found for requested range"
        write_progress("error", 0, 0, int(time.time() * 1000))
        return

    bars_rows = bars_df.to_dicts()
    total = len(bars_rows)
    run_state["total_events_est"] = total
    write_progress("bar", 0, total, int(time.time() * 1000))

    class _BarOrdersAPI:
        def __init__(self) -> None:
            self._orders: List[Dict[str, Any]] = []

        def buy_market(self, qty: float) -> None:
            self._orders.append({"side": "buy", "qty": qty, "type": "market"})

        def sell_market(self, qty: float) -> None:
            self._orders.append({"side": "sell", "qty": qty, "type": "market"})

        def buy_limit(self, qty: float, price: float) -> None:
            self._orders.append({"side": "buy", "qty": qty, "type": "limit", "price": price})

        def sell_limit(self, qty: float, price: float) -> None:
            self._orders.append({"side": "sell", "qty": qty, "type": "limit", "price": price})

        def drain(self) -> List[Dict[str, Any]]:
            orders = self._orders
            self._orders = []
            return orders

    def _normalize_orders(result: Any, orders_api: _BarOrdersAPI) -> List[Dict[str, Any]]:
        orders: List[Dict[str, Any]] = []
        if isinstance(result, dict):
            orders.append(result)
        elif isinstance(result, list):
            orders.extend([item for item in result if isinstance(item, dict)])
        orders.extend(orders_api.drain())
        return orders

    def _apply_bar_orders(
        orders: List[Dict[str, Any]],
        ts: int,
        price: float,
        portfolio: PortfolioState,
        recorder: ReplayRecorder,
    ) -> None:
        for order in orders:
            side_raw = str(order.get("side", "")).lower()
            if side_raw in {"buy", "long", "1"}:
                side = 1
            elif side_raw in {"sell", "short", "-1"}:
                side = -1
            else:
                continue
            qty = float(order.get("qty", 0))
            if qty <= 0:
                continue
            order_type = str(order.get("type", "market")).lower()
            fill_price = price
            if order_type == "limit" and order.get("price") is not None:
                fill_price = float(order.get("price"))
            fee = fill_price * qty * request.fees_bps / 10_000.0
            fill = Fill(
                order_id="bar",
                ts=ts,
                side=side,
                qty=qty,
                price=fill_price,
                fee=fee,
                liquidity="taker",
            )
            update = portfolio.apply_fill(fill)
            recorder.record_fill(
                ts,
                "BUY" if side > 0 else "SELL",
                qty,
                fill_price,
                fee,
                update["pnl"],
                update["position"],
            )

    try:
        strategy = load_python_strategy(request.strategy_source, request.params)
    except Exception as exc:
        run_state["status"] = "error"
        run_state["error"] = f"Strategy load failed: {exc}"
        write_progress("error", 0, total, int(time.time() * 1000))
        return

    portfolio = PortfolioState(cash=100_000.0)
    recorder = ReplayRecorder(max_equity_points=request.max_equity_points)
    market = MarketState(ts=start_ms)
    orders_api = _BarOrdersAPI()
    bars_history: List[Dict[str, Any]] = []

    for idx, bar in enumerate(bars_rows, start=1):
        ts = int(bar.get("ts") or bar.get("bar_ts") or 0)
        close = float(bar.get("close", 0.0))
        market.ts = ts
        market.last_price = close
        bars_history.append(bar)
        result = strategy.handle_bar(bar, market, portfolio, orders_api, bars_history)
        orders = _normalize_orders(result, orders_api)
        if orders:
            _apply_bar_orders(orders, ts, close, portfolio, recorder)
        equity = portfolio.mark(close)
        recorder.record_equity(ts, equity)
        recorder.record_position(ts, portfolio.position.qty, portfolio.position.avg_price, portfolio.position.unrealized_pnl)
        if idx % 250 == 0 or idx == total:
            write_progress("bar", idx, total, int(time.time() * 1000))

    equity_rows = recorder.equity_points
    _compute_drawdowns(equity_rows)
    trades = build_trades_from_fills(recorder.fills)
    tf_ms = parse_tf_to_ms(bar_interval)
    metrics = compute_replay_metrics(equity_rows, trades, recorder.positions, tf_ms)

    result_payload = {
        "run_id": run_id,
        "metrics": metrics,
        "equity": equity_rows,
        "blotter": recorder.fills,
        "trades": trades,
        "positions": recorder.positions,
    }
    _atomic_write_json(run_dir / "result.json", result_payload)
    run_state["result"] = result_payload
    run_state["status"] = "completed"
    write_progress("complete", total, total, int(time.time() * 1000))


def _replay_worker(run_id: str, request: ReplayRunRequest) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    run_dir = settings.data_root / "runs" / run_id
    progress_path = run_dir / "progress.json"
    result_path = run_dir / "result.json"
    perf_path = run_dir / "perf.json"
    run_state["run_dir"] = run_dir
    run_state["progress_path"] = progress_path
    start_dt, end_dt = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)

    stats = estimate_event_counts(settings, request.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else None
    config = ReplayConfig(
        symbol=request.symbol,
        start_ts=start_ms,
        end_ts=end_ms,
        depth_levels=settings.depth_levels,
        fees_bps=request.fees_bps,
        maker_fee_bps=request.maker_fee_bps,
        taker_fee_bps=request.taker_fee_bps,
        fill_model=_parse_fill_model(request.fill_model),
        market_fill=_parse_market_fill(request.market_fill),
        slippage_bps=request.slippage_bps,
        queue_alpha=request.queue_alpha,
        latency_ms=request.latency_ms,
        seed=request.seed,
        deterministic=request.deterministic,
        bar_interval_ms=bar_interval_ms,
        max_equity_points=request.max_equity_points,
        progress_interval_ms=request.progress_interval_ms,
    )

    strategy = None
    if request.strategy_source:
        strategy = load_python_strategy(request.strategy_source, request.params)

    perf = PerfTracker()

    def timed_iter(iterator: Iterator[object]) -> Iterator[object]:
        while True:
            t0 = time.perf_counter()
            try:
                item = next(iterator)
            except StopIteration:
                return
            perf.mark_decode(time.perf_counter() - t0)
            yield item

    trades_iter = timed_iter(iter_trade_events(settings, request.symbol, start_ms, end_ms))
    snapshots_iter = timed_iter(iter_snapshot_events(settings, request.symbol, start_ms, end_ms))
    engine = MarketReplayEngine(
        config, trades_iter, snapshots_iter, stats=stats, strategy=strategy, perf=perf
    )
    run_state["engine"] = engine

    total_events = stats.trades + stats.snapshots
    run_state["total_events_est"] = total_events
    last_progress_ts = time.perf_counter()
    last_progress_events = 0
    progress_interval_s = max(request.progress_interval_ms / 1000.0, 0.05)

    def write_progress(events: int, ts: int, stage: str = "replay") -> None:
        nonlocal last_progress_ts, last_progress_events
        now = time.perf_counter()
        if now - last_progress_ts < progress_interval_s and events != 0:
            return
        delta_events = events - last_progress_events
        delta_time = max(now - last_progress_ts, 1e-6)
        ev_per_s = round(delta_events / delta_time, 2)
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": events,
            "total_events_est": total_events,
            "pct": round((events / total_events) * 100, 2) if total_events else 0.0,
            "ev_per_s": ev_per_s,
            "ts": ts,
        }
        t0 = time.perf_counter()
        _atomic_write_json(progress_path, payload)
        perf.mark_sink(time.perf_counter() - t0)
        perf.mark_progress_write()
        last_progress_ts = now
        last_progress_events = events
        run_state["events_processed"] = events

    def emit(payload: Dict[str, Any]) -> None:
        event_type = payload.get("type")
        if event_type == "progress":
            write_progress(
                int(payload.get("events", 0)),
                int(payload.get("ts", 0)),
                stage="replay",
            )

    write_progress(0, start_ms, stage="init")

    try:
        result = engine.run(emit=emit)
    except Exception as exc:
        run_state["error"] = str(exc)
        write_progress(perf.events_processed, int(time.time() * 1000), stage="error")
        run_state["status"] = "error"
        perf.finish()
        t0 = time.perf_counter()
        _atomic_write_json(perf_path, perf.to_dict())
        perf.mark_sink(time.perf_counter() - t0)
        return

    run_state["result"] = result
    write_progress(result.events_processed, int(time.time() * 1000), stage="complete")
    run_state["status"] = "completed"
    perf.finish()
    t0 = time.perf_counter()
    _atomic_write_json(perf_path, perf.to_dict())
    perf.mark_sink(time.perf_counter() - t0)

    result_payload = {
        "run_id": run_id,
        "metrics": result.metrics,
        "equity": result.equity,
        "blotter": result.blotter,
        "trades": result.trades,
        "positions": result.positions,
    }
    t0 = time.perf_counter()
    _atomic_write_json(result_path, result_payload)
    perf.mark_sink(time.perf_counter() - t0)
    logger.info("replay_perf run_id=%s %s", run_id, perf.to_dict())


def _cpp_worker(run_id: str, request: ReplayRunRequest) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    settings = load_settings()
    repo_root = Path(__file__).resolve().parents[4]
    cpp_engine = _find_cpp_engine(repo_root)
    if not cpp_engine:
        run_state["status"] = "error"
        run_state["error"] = "C++ engine binary not found"
        return

    run_dir = run_state.get("run_dir") or (settings.data_root / "runs" / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    progress_path = run_state.get("progress_path") or (run_dir / "progress.json")
    run_state["progress_path"] = progress_path

    start_dt, end_dt = parse_datetime_range(request.start, request.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else 60_000
    stats = estimate_event_counts(settings, request.symbol, start_ms, end_ms)
    total_events = stats.trades + stats.snapshots
    run_state["total_events_est"] = total_events

    last_progress_ts = time.perf_counter()
    last_progress_events = 0

    def write_progress(stage: str, processed: int, ts: int) -> None:
        nonlocal last_progress_ts, last_progress_events
        now = time.perf_counter()
        delta_events = processed - last_progress_events
        delta_time = max(now - last_progress_ts, 1e-6)
        ev_per_s = round(delta_events / delta_time, 2) if processed else 0.0
        payload = {
            "run_id": run_id,
            "stage": stage,
            "processed_events": processed,
            "total_events_est": total_events,
            "pct": round((processed / total_events) * 100, 2) if total_events else 0.0,
            "ev_per_s": ev_per_s,
            "ts": ts,
        }
        _atomic_write_json(progress_path, payload)
        last_progress_ts = now
        last_progress_events = processed
        run_state["events_processed"] = processed

    write_progress("init", 0, start_ms)

    events_dir = settings.data_root / "events"
    events_dir.mkdir(parents=True, exist_ok=True)
    start_tag = start_dt.strftime("%Y%m%d")
    end_tag = end_dt.strftime("%Y%m%d")
    event_bin = events_dir / f"{request.symbol}_{start_tag}_{end_tag}_d{settings.depth_levels}.bin"
    run_state["event_bin"] = event_bin

    if event_bin.exists() and not _event_bin_complete(event_bin):
        logger.warning("event_bin_incomplete rebuild path=%s", event_bin)
    if not event_bin.exists() or not _event_bin_complete(event_bin):
        write_progress("build", 0, start_ms)
        last_build_emit = [time.perf_counter()]

        def build_cb(count: int) -> None:
            now = time.perf_counter()
            if now - last_build_emit[0] < 0.5 and count:
                return
            write_progress("build", count, int(time.time() * 1000))
            last_build_emit[0] = now

        try:
            count = build_event_bin_ms(
                settings,
                request.symbol,
                start_ms,
                end_ms,
                event_bin,
                progress_cb=build_cb,
                progress_every=250_000,
            )
            write_progress("build_complete", count, int(time.time() * 1000))
            if count == 0:
                run_state["status"] = "error"
                run_state["error"] = "No events found for requested range"
                write_progress("error", 0, int(time.time() * 1000))
                return
        except Exception as exc:
            run_state["status"] = "error"
            run_state["error"] = str(exc)
            write_progress("error", 0, int(time.time() * 1000))
            return

    bridge_proc = None
    if request.strategy_source:
        bridge_dir = run_dir / "bridge"
        bridge_dir.mkdir(parents=True, exist_ok=True)
        bridge_config = {
            "bar_feed": str(bridge_dir / "bar_feed.jsonl"),
            "orders_out": str(bridge_dir / "orders.json"),
            "strategy_source": request.strategy_source,
            "params": request.params or {},
        }
        bridge_path = bridge_dir / "bridge.json"
        _atomic_write_json(bridge_path, bridge_config)
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join(
            [str(repo_root / "backend" / "py" / "src"), env.get("PYTHONPATH", "")]
        ).strip(os.pathsep)
        bridge_log = (bridge_dir / "bridge.log").open("a", encoding="utf-8")
        bridge_proc = subprocess.Popen(
            [sys.executable, "-m", "bmxbt.strategy_bridge", "--config", str(bridge_path)],
            cwd=repo_root,
            env=env,
            stdout=bridge_log,
            stderr=subprocess.STDOUT,
        )
        run_state["bridge_process"] = bridge_proc

    cmd = [
        str(cpp_engine),
        "--input",
        str(event_bin),
        "--output",
        str(run_dir),
        "--bar-interval-ms",
        str(bar_interval_ms),
        "--progress-interval-ms",
        str(request.progress_interval_ms),
        "--fees-bps",
        str(request.fees_bps),
        "--fill-model",
        str(request.fill_model),
        "--market-fill",
        str(request.market_fill),
        "--slippage-bps",
        str(request.slippage_bps),
        "--queue-alpha",
        str(request.queue_alpha),
        "--latency-ms",
        str(request.latency_ms),
        "--seed",
        str(request.seed),
        "--deterministic",
        str(bool(request.deterministic)).lower(),
        "--run-id",
        run_id,
    ]
    if os.getenv("BMXBT_CPP_MMAP", "1").lower() not in {"0", "false", "no"}:
        cmd.append("--mmap")
    if request.strategy_source:
        cmd += ["--python-bridge", str(run_dir / "bridge")]

    log_path = run_dir / "engine.log"
    log_handle = log_path.open("a", encoding="utf-8")
    proc = subprocess.Popen(
        cmd,
        cwd=repo_root,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    run_state["process"] = proc
    run_state["log_path"] = log_path

    started = time.perf_counter()
    proc.wait()
    elapsed = time.perf_counter() - started
    if bridge_proc and bridge_proc.poll() is None:
        try:
            bridge_proc.terminate()
        except Exception:
            pass

    if proc.returncode != 0:
        run_state["status"] = "error"
        run_state["error"] = f"C++ engine exit={proc.returncode}"
        return

    equity_rows = _read_jsonl(run_dir / "equity.jsonl")
    blotter_rows = _read_jsonl(run_dir / "blotter.jsonl")
    _compute_drawdowns(equity_rows)
    positions: List[Dict[str, Any]] = []
    if blotter_rows:
        portfolio = PortfolioState(cash=100_000.0)
        for row in blotter_rows:
            side_raw = str(row.get("side", "")).upper()
            side = 1 if side_raw == "BUY" else -1
            fill = Fill(
                order_id="cpp",
                ts=int(row.get("ts", 0)),
                side=side,
                qty=float(row.get("qty", 0.0)),
                price=float(row.get("price", 0.0)),
                fee=float(row.get("fee", 0.0)),
                liquidity="taker",
            )
            update = portfolio.apply_fill(fill)
            row["pnl"] = update["pnl"]
            row["position"] = update["position"]
            portfolio.mark(fill.price)
            positions.append(
                {
                    "ts": fill.ts,
                    "position_qty": portfolio.position.qty,
                    "avg_price": portfolio.position.avg_price,
                    "unrealized_pnl": portfolio.position.unrealized_pnl,
                }
            )
    trades = build_trades_from_fills(blotter_rows)
    metrics = compute_replay_metrics(equity_rows, trades, positions, bar_interval_ms)
    metrics_path = run_dir / "metrics.json"
    if metrics_path.exists():
        try:
            metrics_cpp = json.loads(metrics_path.read_text(encoding="utf-8"))
            if isinstance(metrics_cpp, dict):
                metrics = {**metrics_cpp, **metrics}
        except Exception:
            pass

    result_payload = {
        "run_id": run_id,
        "metrics": metrics,
        "equity": equity_rows,
        "blotter": blotter_rows,
        "trades": trades,
        "positions": positions,
    }
    _atomic_write_json(run_dir / "result.json", result_payload)

    perf_path = run_dir / "perf.json"
    perf_payload = {}
    if perf_path.exists():
        try:
            perf_payload = json.loads(perf_path.read_text(encoding="utf-8"))
        except Exception:
            perf_payload = {}
    perf_payload.setdefault("engine", "cpp")
    perf_payload.setdefault("events_processed", len(equity_rows))
    perf_payload["elapsed_s"] = round(elapsed, 6)
    _atomic_write_json(perf_path, perf_payload)

    run_state["result"] = result_payload
    run_state["status"] = "completed"


@app.post("/replay/run", response_model=ApiResponse[ReplayRunData])
def replay_run(request: ReplayRunRequest) -> ApiResponse[ReplayRunData]:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay engine only supports python strategies")
    run_id = f"REPLAY-{uuid.uuid4().hex[:8]}"
    settings = load_settings()
    run_dir = settings.data_root / "runs" / run_id
    REPLAY_RUNS[run_id] = {
        "status": "running",
        "queue": Queue(maxsize=2000),
        "engine": None,
        "result": None,
        "run_dir": run_dir,
        "progress_path": run_dir / "progress.json",
    }
    repo_root = Path(__file__).resolve().parents[4]
    use_cpp = _should_use_cpp(repo_root)
    strategy_needs_events = False
    if request.strategy_source and request.language == "python":
        strategy_needs_events = _strategy_needs_event_callbacks(request.strategy_source)
        if strategy_needs_events:
            use_cpp = False
            logger.info("replay_force_python_event_callbacks run_id=%s", run_id)
    mode = (request.mode or "replay").lower()
    if mode in {"bar", "auto"} and request.strategy_source:
        if mode == "bar" or (mode == "auto" and not strategy_needs_events):
            use_cpp = False
            thread = threading.Thread(target=_bar_replay_worker, args=(run_id, request), daemon=True)
            REPLAY_RUNS[run_id]["thread"] = thread
            thread.start()
            payload = ReplayRunData(run_id=run_id)
            return ApiResponse(data=payload)
    if use_cpp:
        thread = threading.Thread(target=_cpp_worker, args=(run_id, request), daemon=True)
        REPLAY_RUNS[run_id]["thread"] = thread
        thread.start()
    else:
        use_subprocess = os.getenv("BMXBT_REPLAY_SUBPROCESS", "").lower() in {"1", "true", "yes"}
        if use_subprocess:
            run_dir.mkdir(parents=True, exist_ok=True)
            request_payload = request.model_dump()
            request_payload["run_id"] = run_id
            request_path = run_dir / "request.json"
            _atomic_write_json(request_path, request_payload)
            env = os.environ.copy()
            env["PYTHONPATH"] = os.pathsep.join(
                [str(repo_root / "backend" / "py" / "src"), env.get("PYTHONPATH", "")]
            ).strip(os.pathsep)
            log_path = run_dir / "engine.log"
            log_handle = log_path.open("a", encoding="utf-8")
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "bmxbt.engine.replay.cli",
                    "--config",
                    str(request_path),
                    "--run-id",
                    run_id,
                ],
                cwd=repo_root,
                env=env,
                stdout=log_handle,
                stderr=subprocess.STDOUT,
            )
            REPLAY_RUNS[run_id]["process"] = proc
            REPLAY_RUNS[run_id]["log_path"] = log_path

            def _watch_process() -> None:
                proc.wait()
                run_state = REPLAY_RUNS.get(run_id)
                if not run_state:
                    return
                if proc.returncode == 0:
                    run_state["status"] = "completed"
                else:
                    run_state["status"] = "error"
                    run_state["error"] = f"replay subprocess exit={proc.returncode}"
                result_path = run_dir / "result.json"
                if result_path.exists():
                    try:
                        run_state["result"] = json.loads(result_path.read_text(encoding="utf-8"))
                    except Exception:
                        pass

            watcher = threading.Thread(target=_watch_process, daemon=True)
            REPLAY_RUNS[run_id]["thread"] = watcher
            watcher.start()
        else:
            thread = threading.Thread(target=_replay_worker, args=(run_id, request), daemon=True)
            REPLAY_RUNS[run_id]["thread"] = thread
            thread.start()
    payload = ReplayRunData(run_id=run_id)
    return ApiResponse(data=payload)


@app.post("/replay/abort", response_model=ApiResponse[HealthStatus])
def replay_abort(request: ReplayAbortRequest) -> ApiResponse[HealthStatus]:
    run_state = REPLAY_RUNS.get(request.run_id)
    if not run_state:
        raise HTTPException(status_code=404, detail="Run not found")
    engine = run_state.get("engine")
    if engine:
        engine.cancel()
    proc = run_state.get("process")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
        except Exception:
            pass
    run_state["status"] = "aborted"
    progress_path = run_state.get("progress_path")
    if progress_path:
        _atomic_write_json(
            Path(progress_path),
            {
                "run_id": request.run_id,
                "stage": "aborted",
                "processed_events": run_state.get("events_processed", 0),
                "total_events_est": run_state.get("total_events_est", 0),
                "pct": 0.0,
                "ev_per_s": 0.0,
                "ts": int(time.time() * 1000),
            },
        )
    return ApiResponse(data=HealthStatus(status="aborted"))


@app.get("/replay/stream")
def replay_stream(run_id: str) -> StreamingResponse:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        raise HTTPException(status_code=404, detail="Run not found")
    progress_path = run_state.get("progress_path")

    def event_stream() -> Iterable[str]:
        sent_terminal = False
        last_progress: Optional[Dict[str, Any]] = None
        while True:
            if progress_path and Path(progress_path).exists():
                try:
                    payload = json.loads(Path(progress_path).read_text(encoding="utf-8"))
                except Exception:
                    payload = None
                if payload and payload != last_progress:
                    last_progress = payload
                    yield f"event: progress\ndata: {json.dumps(payload)}\n\n"

            status = run_state.get("status")
            if status in {"completed", "aborted", "error"} and not sent_terminal:
                payload = {"run_id": run_id}
                if status == "completed":
                    result = run_state.get("result")
                    payload.update(
                        {
                            "type": "complete",
                            "metrics": getattr(result, "metrics", {}),
                            "events_processed": getattr(result, "events_processed", 0),
                            "result_url": f"/replay/results?run_id={run_id}",
                        }
                    )
                elif status == "aborted":
                    payload["type"] = "aborted"
                else:
                    payload.update(
                        {"type": "error", "message": run_state.get("error", "Replay failed")}
                    )
                event_type = payload["type"]
                yield f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"
                sent_terminal = True
                break

            time.sleep(0.2)

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get(
    "/replay/results",
    response_model=ApiResponse[ReplayResultsData],
    response_model_exclude_none=True,
)
def replay_results(run_id: str) -> ApiResponse[ReplayResultsData]:
    run_state = REPLAY_RUNS.get(run_id)
    result = run_state.get("result") if run_state else None
    if result is None and run_state:
        result_path = run_state.get("run_dir")
        if result_path:
            result = _load_result_from_dir(Path(result_path), timeout_s=5.0)
    if result is None and run_state is None:
        settings = load_settings()
        result = _load_result_from_dir(settings.data_root / "runs" / run_id)

    if result is None:
        raise HTTPException(status_code=404, detail="Replay results not found")

    metrics = result.metrics if hasattr(result, "metrics") else result.get("metrics", {})
    equity = result.equity if hasattr(result, "equity") else result.get("equity", [])
    blotter = result.blotter if hasattr(result, "blotter") else result.get("blotter", [])
    trades = result.trades if hasattr(result, "trades") else result.get("trades", [])
    positions = result.positions if hasattr(result, "positions") else result.get("positions", [])

    payload = ReplayResultsData(
        metrics=metrics,
        equity=[EquityPoint(**row) for row in equity],
        blotter=[BlotterRow(**row) for row in blotter],
        trades=[TradeRow(**row) for row in trades],
        positions=[PositionRow(**row) for row in positions],
    )
    return ApiResponse(data=payload)


class StrategyRunRequest(BaseModel):
    """Request for running a strategy backtest"""
    symbol: str
    start: str
    end: str
    tf: str = Field(default="5m")
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_bps: float = Field(default=2.0, ge=0)
    engine_mode: str = Field(default="full")
    # Strategy parameters
    strategy_name: str = Field(default="ma_crossover")
    fast_period: int = Field(default=20, ge=1)
    slow_period: int = Field(default=50, ge=1)
    use_ema: bool = Field(default=False)
    allow_short: bool = Field(default=False)


@app.post("/runs/strategy", response_model=ApiResponse[StrategyRunData])
def run_strategy(request: StrategyRunRequest) -> ApiResponse[StrategyRunData]:
    """
    Run a strategy backtest and return signals for chart visualization.
    
    Returns bars, signals (for markers), trades, equity curve, and metrics.
    """
    import time
    start_time = time.time()
    
    from bmxbt.backtest.strategies import run_ma_crossover, compute_strategy_metrics
    
    settings = load_settings()
    
    # Load bars
    bars_df, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        request.symbol,
        request.tf,
        request.start,
        request.end,
    )
    
    if bars_df.is_empty():
        raise HTTPException(
            status_code=404, 
            detail=f"No bars found for {request.symbol} from {request.start} to {request.end}. Please ingest data first."
        )
    
    # Rename ts column for consistency
    if "ts" in bars_df.columns:
        bars_df = bars_df.rename({"ts": "bar_ts"})
    
    # Run strategy
    if request.strategy_name == "ma_crossover":
        # Need ts column for strategy
        if "bar_ts" in bars_df.columns:
            strategy_df = bars_df.rename({"bar_ts": "ts"})
        else:
            strategy_df = bars_df
            
        result = run_ma_crossover(
            strategy_df,
            fast_period=request.fast_period,
            slow_period=request.slow_period,
            use_ema=request.use_ema,
            allow_short=request.allow_short,
            qty=1.0
        )
    else:
        raise HTTPException(status_code=400, detail=f"Unknown strategy: {request.strategy_name}")
    
    # Compute metrics
    metrics = compute_strategy_metrics(result.trades, request.fees_bps)
    
    # Build equity curve from trades
    equity_rows = []
    equity = 100_000.0  # Starting capital
    trade_idx = 0
    
    ts_col = "bar_ts" if "bar_ts" in bars_df.columns else "ts"
    for row in bars_df.iter_rows(named=True):
        ts = int(row[ts_col])
        # Apply completed trades
        while trade_idx < len(result.trades) and result.trades[trade_idx]["exit_ts"] <= ts:
            trade = result.trades[trade_idx]
            pnl = trade["pnl"] - trade["fees"]
            equity += pnl
            trade_idx += 1
        equity_rows.append({"ts": ts, "equity": equity})
    
    # Compute drawdown
    peak = 100_000.0
    for row in equity_rows:
        peak = max(peak, row["equity"])
        row["drawdown_pct"] = (peak - row["equity"]) / peak * 100 if peak > 0 else 0
    
    max_drawdown = max(r["drawdown_pct"] for r in equity_rows) if equity_rows else 0
    
    # Calculate Sharpe ratio (simplified)
    if len(equity_rows) > 1:
        returns = []
        for i in range(1, len(equity_rows)):
            prev_eq = equity_rows[i-1]["equity"]
            curr_eq = equity_rows[i]["equity"]
            if prev_eq > 0:
                returns.append((curr_eq - prev_eq) / prev_eq)
        
        if returns:
            avg_return = sum(returns) / len(returns)
            std_return = (sum((r - avg_return) ** 2 for r in returns) / len(returns)) ** 0.5
            sharpe = (avg_return / std_return * (252 ** 0.5)) if std_return > 0 else 0
        else:
            sharpe = 0
    else:
        sharpe = 0
    
    # Add computed metrics
    metrics["sharpe"] = round(sharpe, 2)
    metrics["max_drawdown"] = round(max_drawdown, 2)
    metrics["total_return"] = round((equity - 100_000.0) / 100_000.0 * 100, 2)

    for row in equity_rows:
        row["drawdown"] = -(row.get("drawdown_pct", 0.0) / 100.0)
    
    runtime_ms = int((time.time() - start_time) * 1000)

    positions = _build_positions_from_trades(bars_df, result.trades)
    blotter = _build_blotter_from_trades(result.trades)
    
    # Store run
    run_id = f"STRAT-{uuid.uuid4().hex[:8]}"
    RUNS[run_id] = {
        "type": "strategy",
        "strategy": request.strategy_name,
        "signals": [s.to_dict() for s in result.signals],
        "trades": result.trades,
        "equity": equity_rows,
        "positions": positions,
        "metrics": metrics,
        "blotter": blotter,
        "created_at": datetime.now(tz=timezone.utc).isoformat(),
    }
    
    payload = StrategyRunData(
        run_id=run_id,
        signals=[SignalRow(**signal.to_dict()) for signal in result.signals],
        trades=[TradeRow(**trade) for trade in result.trades],
        equity=[EquityPoint(**row) for row in equity_rows],
        metrics=metrics,
        debug={
            "bars_loaded": bars_df.height,
            "runtime_ms": runtime_ms,
            "strategy": request.strategy_name,
            "params": {
                "fast_period": request.fast_period,
                "slow_period": request.slow_period,
                "use_ema": request.use_ema,
            },
        },
    )
    return ApiResponse(data=payload)


@app.get("/runs/{run_id}/signals", response_model=ApiResponse[SignalsData])
def run_signals(run_id: str) -> ApiResponse[SignalsData]:
    """Get signals for a run (for chart markers)"""
    run = RUNS.get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    payload = SignalsData(signals=[SignalRow(**row) for row in run.get("signals", [])])
    return ApiResponse(data=payload)
