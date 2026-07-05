from __future__ import annotations

from typing import Any, Dict, Generic, List, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field

from .runtime import API_VERSION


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
    fee_stress: bool = Field(default=False)


class RunResponse(BaseModel):
    run_id: str


class RunSummary(BaseModel):
    run_id: str
    type: Optional[str] = None
    strategy: Optional[str] = None
    symbol: Optional[str] = None
    tf: Optional[str] = None
    start: Optional[str] = None
    end: Optional[str] = None
    created_at: Optional[str] = None
    metrics: Dict[str, Any] = Field(default_factory=dict)


class RunListData(BaseModel):
    runs: List[RunSummary] = Field(default_factory=list)


class RunDetailData(BaseModel):
    run_id: str
    config: Dict[str, Any] = Field(default_factory=dict)
    metrics: Dict[str, Any] = Field(default_factory=dict)


class RunDiffData(BaseModel):
    base: str
    other: str
    config_diff: List[Dict[str, Any]] = Field(default_factory=list)
    metric_diff: List[Dict[str, Any]] = Field(default_factory=list)


class SweepResponse(BaseModel):
    runs: List[Dict[str, object]]
    best_by_sharpe: Optional[str]
    best_by_pnl: Optional[str]
    best: Optional[Dict[str, object]]
    most_robust: Optional[str] = None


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


class PolymarketRunRequest(BaseModel):
    symbol: str
    start: str
    end: str
    k: int = Field(default=0, ge=0, le=14)
    min_body_bps: float = Field(default=0.0, ge=0.0)
    min_volume_quantile: float = Field(default=0.0, ge=0.0, le=1.0)
    weekday_mode: str = Field(default="utc_weekend")
    require_full_window: bool = Field(default=True)
    seed: int = Field(default=42, ge=0)


class PolymarketOptimizeRequest(BaseModel):
    symbol: str
    start: str
    end: str
    k_values: Optional[List[int]] = None
    min_body_bps_values: Optional[List[float]] = None
    min_volume_quantile_values: Optional[List[float]] = None
    weekday_mode: str = Field(default="utc_weekend")
    require_full_window: bool = Field(default=True)
    train_end: Optional[str] = None
    seed: int = Field(default=42, ge=0)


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


class DeepcoinBalanceRow(ApiModel):
    currency: str
    equity: float
    available: float
    frozen: float
    unrealized_pnl: float


class DeepcoinPositionRow(ApiModel):
    instrument_id: str
    side: str
    size: float
    entry_price: float
    mark_price: float
    liquidation_price: float
    leverage: float
    unrealized_pnl: float
    margin_mode: str
    updated_at_ms: Optional[int] = None


class DeepcoinOrderRow(ApiModel):
    order_id: str
    client_order_id: str
    instrument_id: str
    side: str
    status: str
    order_type: str
    price: float
    average_fill_price: float
    size: float
    filled_size: float
    created_at_ms: Optional[int] = None
    updated_at_ms: Optional[int] = None


class DeepcoinFillRow(ApiModel):
    trade_id: str
    order_id: str
    instrument_id: str
    side: str
    price: float
    size: float
    fee: float
    fee_currency: str
    ts_ms: Optional[int] = None


class DeepcoinAccountOverview(BaseModel):
    as_of_utc: str
    provider: str
    uid: Optional[str] = None
    account_label: str
    inst_type: str
    rest_base: str
    private_ws_url: str
    configured: bool
    connected: bool
    status: str
    selected_instrument_id: Optional[str] = None
    primary_currency: str
    primary_equity: float
    primary_available: float
    primary_frozen: float
    primary_unrealized_pnl: float
    balances: List[DeepcoinBalanceRow] = Field(default_factory=list)
    positions: List[DeepcoinPositionRow] = Field(default_factory=list)
    recent_orders: List[DeepcoinOrderRow] = Field(default_factory=list)
    recent_fills: List[DeepcoinFillRow] = Field(default_factory=list)
    error: Optional[str] = None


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


class OptimizationRunRequest(BaseModel):
    strategy_source: str
    language: str
    dataset: OptimizationDataset
    params: Dict[str, Any]
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_bps: float = Field(default=0.0, ge=0)
    engine_mode: str = Field(default="full")
    position_mode: str = Field(default="net")


class StreamingRunRequest(BaseModel):
    symbol: str
    start: str
    end: str
    strategy_type: str = Field(default="momentum")
    bar_interval: str = Field(default="1m")
    initial_capital: float = Field(default=100_000.0)
    fees_bps: float = Field(default=2.0, ge=0)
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
    max_leverage: float = Field(default=1.0, ge=0)
    position_mode: str = Field(default="net")
    risk_enabled: bool = Field(default=False)
    risk_limits: Dict[str, Any] = Field(default_factory=dict)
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
    risk_events: List[Dict[str, Any]] = Field(default_factory=list)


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
    max_leverage: float = Field(default=1.0, ge=0)
    position_mode: str = Field(default="net")
    risk_enabled: bool = Field(default=False)
    risk_limits: Dict[str, Any] = Field(default_factory=dict)
    deterministic: bool = Field(default=True)


class StrategyRunRequest(BaseModel):
    symbol: str
    start: str
    end: str
    tf: str = Field(default="5m")
    fees_bps: float = Field(default=2.0, ge=0)
    slippage_bps: float = Field(default=2.0, ge=0)
    engine_mode: str = Field(default="full")
    strategy_name: str = Field(default="ma_crossover")
    fast_period: int = Field(default=20, ge=1)
    slow_period: int = Field(default=50, ge=1)
    use_ema: bool = Field(default=False)
    allow_short: bool = Field(default=False)
