from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List

import polars as pl
from fastapi import APIRouter, HTTPException

from bmxbt.api_helpers import load_market_bars
from bmxbt.config import load_settings
from bmxbt.io.scan import scan_lake_ts
from bmxbt.research.polymarket_15m_direction import run_backtest, run_optimizer
from bmxbt.strategy_parser import (
    build_strategy_id,
    parse_strategy_params,
    parse_strategy_params_with_warnings,
)
from bmxbt.utils import parse_tf_to_ms

from ..contracts import (
    ApiResponse,
    FootprintBin,
    FootprintData,
    FootprintSummary,
    HealthStatus,
    MarketBar,
    MarketBarsData,
    PolymarketOptimizeRequest,
    PolymarketRunRequest,
    StrategyParam,
    StrategyParamsData,
    StrategyParamSpec,
    StrategyParamsRequest,
    StrategyParseRequest,
    StrategyParseResponse,
)
from ..runtime import logger


router = APIRouter()


@router.get("/health", response_model=ApiResponse[HealthStatus])
def health() -> ApiResponse[HealthStatus]:
    return ApiResponse(data=HealthStatus(status="ok"))


@router.post("/api/strategy/parse", response_model=ApiResponse[StrategyParseResponse])
def parse_strategy(request: StrategyParseRequest) -> ApiResponse[StrategyParseResponse]:
    params = parse_strategy_params(request.language, request.source)
    payload = StrategyParseResponse(
        strategy_id=build_strategy_id(request.language, request.source),
        params=[StrategyParam(**param) for param in params],
    )
    return ApiResponse(data=payload)


@router.post("/api/strategy/params", response_model=ApiResponse[StrategyParamsData])
def parse_strategy_params_endpoint(
    request: StrategyParamsRequest,
) -> ApiResponse[StrategyParamsData]:
    params, warnings = parse_strategy_params_with_warnings(request.language, request.code)
    payload = StrategyParamsData(params=[StrategyParamSpec(**param) for param in params])
    return ApiResponse(data=payload, warnings=warnings)


@router.post("/research/polymarket15m/run", response_model=ApiResponse[Dict[str, Any]])
def polymarket15m_run(request: PolymarketRunRequest) -> ApiResponse[Dict[str, Any]]:
    settings = load_settings()
    try:
        payload = run_backtest(
            settings=settings,
            symbol=request.symbol,
            start=request.start,
            end=request.end,
            k=request.k,
            min_body_bps=request.min_body_bps,
            min_volume_quantile=request.min_volume_quantile,
            weekday_mode=request.weekday_mode,
            require_full_window=request.require_full_window,
            seed=request.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return ApiResponse(data=payload)


@router.post("/research/polymarket15m/optimize", response_model=ApiResponse[Dict[str, Any]])
def polymarket15m_optimize(
    request: PolymarketOptimizeRequest,
) -> ApiResponse[Dict[str, Any]]:
    settings = load_settings()
    k_values = request.k_values or list(range(15))
    min_body_bps_values = request.min_body_bps_values or [0.0]
    min_volume_quantile_values = request.min_volume_quantile_values or [0.0]
    try:
        payload = run_optimizer(
            settings=settings,
            symbol=request.symbol,
            start=request.start,
            end=request.end,
            k_values=k_values,
            min_body_bps_values=min_body_bps_values,
            min_volume_quantile_values=min_volume_quantile_values,
            weekday_mode=request.weekday_mode,
            require_full_window=request.require_full_window,
            train_end=request.train_end,
            seed=request.seed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return ApiResponse(data=payload)


@router.get("/market/bars", response_model=ApiResponse[MarketBarsData])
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
        bars, meta = load_market_bars(settings.cache_root, settings.lake_root, symbol, tf, start, end)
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


@router.get("/market/footprint", response_model=ApiResponse[FootprintData])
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

    bar = None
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
        lf = scan_lake_ts(settings.lake_root, dataset, symbol, candle_start, candle_end)
        if lf is None:
            continue
        df = lf.collect()
        if not df.is_empty():
            trades_df = df
            source = dataset
            break

    if trades_df.is_empty():
        summary: Dict[str, Any] = {}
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

    for trade_price, qty, side in zip(prices, qtys, sides):
        bin_price = math.floor(trade_price / bin_size) * bin_size
        if bin_price not in bin_data:
            bin_data[bin_price] = {"buy": 0.0, "sell": 0.0}
        if side > 0:
            bin_data[bin_price]["buy"] += qty
        else:
            bin_data[bin_price]["sell"] += qty

    bins: List[Dict[str, Any]] = []
    for price_level in sorted(bin_data.keys()):
        buy_vol = bin_data[price_level]["buy"]
        sell_vol = bin_data[price_level]["sell"]
        total = buy_vol + sell_vol
        delta = buy_vol - sell_vol
        imbalance = ""
        if total >= min_volume:
            ratio = abs(delta) / total if total > 0 else 0.0
            if ratio >= imbalance_threshold:
                imbalance = "buy" if delta > 0 else "sell"
        bins.append(
            {
                "price": round(price_level, 2),
                "buy_vol": round(buy_vol, 4),
                "sell_vol": round(sell_vol, 4),
                "total": round(total, 4),
                "delta": round(delta, 4),
                "imbalance": imbalance,
            }
        )

    total_buy = sum(item["buy_vol"] for item in bins)
    total_sell = sum(item["sell_vol"] for item in bins)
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
