from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path


@dataclasses.dataclass
class WSConfig:
    base_url: str = "wss://fstream.binance.com/stream"
    rest_depth_url: str = "https://fapi.binance.com/fapi/v1/depth"
    rest_trades_url: str = "https://fapi.binance.com/fapi/v1/aggTrades"
    rest_mark_url: str = "https://fapi.binance.com/fapi/v1/premiumIndex"
    rest_depth_poll_ms: int = 1500
    rest_trades_poll_ms: int = 300
    rest_mark_poll_ms: int = 1000
    reconnect_min_s: float = 1.0
    reconnect_max_s: float = 60.0
    reconnect_factor: float = 2.0
    receive_timeout_s: float = 70.0


@dataclasses.dataclass
class FeatureConfig:
    windows_s: tuple[int, int] = (60, 300)
    top_n_levels: int = 20
    depth_near_bps: float = 5.0
    latency_warn_ms: int = 1200
    normalizer_gamma: float = 0.02
    hawkes_mu: float = 0.1
    hawkes_alpha: float = 0.35
    hawkes_beta: float = 1.2
    sign_memory_trades: int = 200


@dataclasses.dataclass
class LabelConfig:
    horizons_s: tuple[int, int] = (60, 300)
    c_u: float = 2.0
    c_d: float = 1.5
    clip_min_pct: float = 0.003
    clip_max_pct: float = 0.025


@dataclasses.dataclass
class ModelConfig:
    ftrl_alpha: float = 0.06
    ftrl_beta: float = 1.0
    ftrl_l1: float = 0.0
    ftrl_l2: float = 1e-4
    brier_alpha: float = 0.02
    calibration_bins: int = 20
    drift_fast_alpha: float = 0.08
    drift_slow_alpha: float = 0.01
    drift_trigger_ratio: float = 1.35


@dataclasses.dataclass
class StrategyConfig:
    spread_max_frac: float = 0.0008
    p_exit: float = 0.48
    stable_direction_seconds: int = 4
    judgment_seconds: int = 180
    judgment_progress_frac_of_d: float = 0.6
    cooldown_seconds: int = 15 * 60
    w_flow: float = 0.7
    w_mp: float = 0.6
    w_paper_micro: float = 0.45
    w_paper_nn: float = 0.35
    w_paper_lasso: float = 0.30
    paper_blend: float = 0.35
    paper_consensus_min: int = 0
    paper_head_weight_micro: float = 0.45
    paper_head_weight_nn: float = 0.30
    paper_head_weight_lasso: float = 0.25
    auto_weight_from_backtest: bool = True
    auto_weight_min_floor: float = 0.12
    backtest_summary_json: str = ""
    threshold_arms: tuple[tuple[float, float], ...] = (
        (0.54, 0.0002),
        (0.55, 0.0004),
        (0.57, 0.0006),
        (0.60, 0.0010),
    )


@dataclasses.dataclass
class ExecutionConfig:
    taker_fee: float = 0.0005
    slip_min_frac: float = 0.0001
    impact_coeff: float = 0.15
    trailing_frac: float = 0.002
    daily_loss_u_limit: float = 50.0
    daily_kill_consecutive_fails: int = 3
    cooldown_on_two_fails: bool = True


@dataclasses.dataclass
class PathsConfig:
    root: Path
    run_dir: Path


@dataclasses.dataclass
class AppConfig:
    symbol: str = "BTCUSDT"
    paper: bool = True
    transport: str = "ws"
    notional: float = 2500.0
    panel_leverage: float = 25.0
    include_klines: bool = False
    runtime_seconds: int | None = None

    ws: WSConfig = dataclasses.field(default_factory=WSConfig)
    features: FeatureConfig = dataclasses.field(default_factory=FeatureConfig)
    labels: LabelConfig = dataclasses.field(default_factory=LabelConfig)
    model: ModelConfig = dataclasses.field(default_factory=ModelConfig)
    strategy: StrategyConfig = dataclasses.field(default_factory=StrategyConfig)
    execution: ExecutionConfig = dataclasses.field(default_factory=ExecutionConfig)
    paths: PathsConfig | None = None


def make_run_dir(project_root: Path, symbol: str) -> Path:
    now = dt.datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    run_dir = project_root / "runs" / f"{symbol.lower()}_{now}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def attach_paths(cfg: AppConfig, project_root: Path) -> AppConfig:
    run_dir = make_run_dir(project_root=project_root, symbol=cfg.symbol)
    cfg.paths = PathsConfig(root=project_root, run_dir=run_dir)
    return cfg
