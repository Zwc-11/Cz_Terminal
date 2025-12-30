from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
import time
import uuid
import itertools
import concurrent.futures
from typing import Any, Dict, Generic, Iterable, List, Optional, TypeVar
from queue import Queue, Empty
import threading

from fastapi import FastAPI, HTTPException, WebSocket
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
    MarketReplayEngine,
    ReplayConfig,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    load_python_strategy,
)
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


@app.post("/api/optimize/grid/stream")
def optimize_grid_stream(request: OptimizationRequest) -> StreamingResponse:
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

        yield json.dumps({"version": API_VERSION, "type": "meta", "total": total}) + "\n"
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
                yield json.dumps(payload) + "\n"

            yield json.dumps(
                {
                    "version": API_VERSION,
                    "type": "complete",
                    "best": best_row,
                    "completed": completed,
                    "total": total,
                }
            ) + "\n"
        except Exception as exc:
            yield json.dumps(
                {"version": API_VERSION, "type": "error", "message": str(exc)}
            ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


@app.post("/sweep/run")
def replay_sweep(request: ReplaySweepRequest) -> StreamingResponse:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay sweep only supports python strategies")
    if not request.params:
        raise HTTPException(status_code=400, detail="Provide parameters for sweep")

    param_names = [param.name for param in request.params]
    param_values = [param.values for param in request.params]
    if any(len(values) == 0 for values in param_values):
        raise HTTPException(status_code=400, detail="All parameters must include values")

    total = 1
    for values in param_values:
        total *= len(values)

    settings = load_settings()
    start_dt, end_dt = parse_datetime_range(request.dataset.start, request.dataset.end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)
    stats = estimate_event_counts(settings, request.dataset.symbol, start_ms, end_ms)
    bar_interval_ms = parse_tf_to_ms(request.bar_interval) if request.bar_interval else None
    metric_key = request.metric
    direction = METRIC_DIRECTIONS.get(metric_key, "max")
    max_workers = max(1, (os.cpu_count() or 2) - 1)
    batch_size = 10

    def run_combo(idx: int, values: List[Any]) -> Dict[str, Any]:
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
        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "meta",
                "total": total,
                "events_total": stats.trades + stats.snapshots,
            }
        ) + "\n"

        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            futures: Dict[concurrent.futures.Future, int] = {}
            combo_iter = iter(enumerate(itertools.product(*param_values)))
            exhausted = False
            while not exhausted or futures:
                while not exhausted and len(futures) < max_workers:
                    try:
                        combo_idx, values = next(combo_iter)
                    except StopIteration:
                        exhausted = True
                        break
                    futures[executor.submit(run_combo, combo_idx, list(values))] = combo_idx

                done, _ = concurrent.futures.wait(
                    futures.keys(), return_when=concurrent.futures.FIRST_COMPLETED
                )
                batch: List[Dict[str, Any]] = []
                for fut in done:
                    futures.pop(fut, None)
                    try:
                        row = fut.result()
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

                if batch:
                    yield json.dumps(
                        {
                            "version": API_VERSION,
                            "type": "batch",
                            "runs": batch,
                            "completed": completed,
                            "total": total,
                            "progress": round((completed / total) * 100, 2) if total else 0.0,
                            "best": best_row,
                        }
                    ) + "\n"

        yield json.dumps(
            {
                "version": API_VERSION,
                "type": "complete",
                "best": best_row,
                "completed": completed,
                "total": total,
            }
        ) + "\n"

    return StreamingResponse(event_stream(), media_type="application/x-ndjson")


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
    params: Dict[str, Any] = Field(default_factory=dict)
    fees_bps: float = Field(default=2.0, ge=0)
    maker_fee_bps: Optional[float] = Field(default=None, ge=0)
    taker_fee_bps: Optional[float] = Field(default=None, ge=0)
    fill_model: str = Field(default="conservative")
    queue_alpha: float = Field(default=0.6, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    seed: int = Field(default=42, ge=0)
    deterministic: bool = Field(default=True)
    max_equity_points: int = Field(default=2000, ge=100)


class ReplayAbortRequest(BaseModel):
    run_id: str


class ReplayRunData(BaseModel):
    run_id: str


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
    fees_bps: float = Field(default=2.0, ge=0)
    maker_fee_bps: Optional[float] = Field(default=None, ge=0)
    taker_fee_bps: Optional[float] = Field(default=None, ge=0)
    fill_model: str = Field(default="conservative")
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


def _replay_worker(run_id: str, request: ReplayRunRequest) -> None:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        return
    queue = run_state["queue"]
    settings = load_settings()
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
        queue_alpha=request.queue_alpha,
        latency_ms=request.latency_ms,
        seed=request.seed,
        deterministic=request.deterministic,
        bar_interval_ms=bar_interval_ms,
        max_equity_points=request.max_equity_points,
    )

    strategy = None
    if request.strategy_source:
        strategy = load_python_strategy(request.strategy_source, request.params)

    trades_iter = iter_trade_events(settings, request.symbol, start_ms, end_ms)
    snapshots_iter = iter_snapshot_events(settings, request.symbol, start_ms, end_ms)
    engine = MarketReplayEngine(config, trades_iter, snapshots_iter, stats=stats, strategy=strategy)
    run_state["engine"] = engine

    def emit(payload: Dict[str, Any]) -> None:
        payload["run_id"] = run_id
        try:
            queue.put(payload, timeout=0.1)
        except Exception:
            pass

    emit(
        {
            "type": "meta",
            "events_total": stats.trades + stats.snapshots,
            "trades_total": stats.trades,
            "snapshots_total": stats.snapshots,
            "start_ms": start_ms,
            "end_ms": end_ms,
        }
    )

    try:
        result = engine.run(emit=emit)
    except Exception as exc:
        emit({"type": "error", "message": str(exc)})
        run_state["status"] = "error"
        return

    run_state["result"] = result
    emit(
        {
            "type": "complete",
            "metrics": result.metrics,
            "events_processed": result.events_processed,
        }
    )
    run_state["status"] = "completed"


@app.post("/replay/run", response_model=ApiResponse[ReplayRunData])
def replay_run(request: ReplayRunRequest) -> ApiResponse[ReplayRunData]:
    if request.language and request.language != "python":
        raise HTTPException(status_code=400, detail="Replay engine only supports python strategies")
    run_id = f"REPLAY-{uuid.uuid4().hex[:8]}"
    REPLAY_RUNS[run_id] = {
        "status": "running",
        "queue": Queue(maxsize=2000),
        "engine": None,
        "result": None,
    }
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
    run_state["status"] = "aborted"
    queue = run_state["queue"]
    try:
        queue.put({"type": "aborted", "run_id": request.run_id}, timeout=0.1)
    except Exception:
        pass
    return ApiResponse(data=HealthStatus(status="aborted"))


@app.get("/replay/stream")
def replay_stream(run_id: str) -> StreamingResponse:
    run_state = REPLAY_RUNS.get(run_id)
    if not run_state:
        raise HTTPException(status_code=404, detail="Run not found")
    queue: Queue = run_state["queue"]

    def event_stream() -> Iterable[str]:
        sent_terminal = False
        while True:
            try:
                payload = queue.get(timeout=1.0)
            except Empty:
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
                            }
                        )
                    elif status == "aborted":
                        payload["type"] = "aborted"
                    else:
                        payload.update({"type": "error", "message": "Replay failed"})
                    event_type = payload["type"]
                    yield f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"
                    sent_terminal = True
                    break
                yield "event: ping\ndata: {}\n\n"
                continue
            event_type = payload.get("type", "message")
            payload.setdefault("run_id", run_id)
            yield f"event: {event_type}\ndata: {json.dumps(payload)}\n\n"
            if event_type in {"complete", "aborted", "error"}:
                sent_terminal = True
                break

    return StreamingResponse(event_stream(), media_type="text/event-stream")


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
