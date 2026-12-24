from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

import argparse
import sys

import numpy as np
import pandas as pd

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from common.replay_runner import run_replay_with_source  # noqa: F401  # re-exported to execution.py

REPO_ROOT = BACKTESTING_ROOT.parent
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.api_helpers import load_market_bars  # noqa: E402
from bmxbt.config import load_settings  # noqa: E402
from bmxbt.utils import parse_tf_to_ms  # noqa: E402,F401  # re-exported to pipeline.py

ROOT = BACKTESTING_ROOT
RESULTS_DIR = ROOT / "results"
COMMON_STRATEGY_SOURCE = ROOT / "common" / "replay_signal_strategy.py"

BINANCE_UM_LIQUID_SLIPPAGE_BPS: Dict[str, float] = {
    # Small additive slippage assumptions for highly liquid USD-M perps.
    "BTCUSDT": 0.10,
    "ETHUSDT": 0.15,
    "SOLUSDT": 0.20,
}

EXECUTION_PROFILES: Dict[str, Dict[str, Any]] = {
    "manual": {},
    "binance_um_vip0_taker": {
        "fees_bps": 5.0,
        "market_fill": "depth",
        "include_snapshots": True,
        "symbol_slippage_bps": BINANCE_UM_LIQUID_SLIPPAGE_BPS,
        "default_slippage_bps": 0.25,
        "notes": "Binance USD-M VIP0 taker fee profile (0.05%) with low slippage for liquid perps.",
    },
    "binance_um_vip0_taker_bnb": {
        "fees_bps": 4.5,
        "market_fill": "depth",
        "include_snapshots": True,
        "symbol_slippage_bps": BINANCE_UM_LIQUID_SLIPPAGE_BPS,
        "default_slippage_bps": 0.25,
        "notes": "Binance USD-M VIP0 taker with BNB fee discount (0.045%).",
    },
}


@dataclass
class StrategyConfig:
    name: str
    score_kind: str
    qty: float
    stop_loss_pct: float | None
    notional_usd: float | None = None  # if set, qty is recomputed from the price of each decision


@dataclass
class PositionSizingConfig:
    mode: str
    reference_price: float
    base_notional_usd: float
    nn_notional_mult: float
    lasso_notional_mult: float
    leverage_multiplier: float


PAPER_ENTRY_METHOD_LIBRARY: Dict[str, Dict[str, str]] = {
    "baseline_score": {
        "paper": "Internal baseline",
        "idea": "Symmetric score-threshold entry with no additional gates.",
    },
    "paper_2602_ofi_regime": {
        "paper": "Explainable Patterns in Cryptocurrency Microstructure (arXiv:2602.00776)",
        "idea": "Only enter when score agrees with trend/flow and liquidity-stability proxies.",
    },
    "paper_soft_nn_confidence": {
        "paper": "Trading strategy for Bitcoin and Ethereum by neural network model (Soft Computing, 2026)",
        "idea": "Gate entries by regime confidence and oscillator sanity bounds.",
    },
    "paper_lasso_factor_regime": {
        "paper": "Taming crypto anomalies: A Lasso-type factor model (RIBAF, 2026)",
        "idea": "Enter only when momentum/trend factors align with low-noise regime.",
    },
    "paper_vpin_toxicity_filter": {
        "paper": "Bitcoin wild moves: order flow toxicity and price jumps (RIBAF, 2026)",
        "idea": "Avoid entries during toxicity/jump-proxy spikes.",
    },
    "paper_rsi_sma_reversal": {
        "paper": "Turkish RSI/SMA crypto trading studies (2024-2025)",
        "idea": "Mean-reversion entry from RSI/Bollinger extremes in calmer volatility.",
    },
    "paper_rf_intraday_prob": {
        "paper": "Portuguese intraday BTC direction random-forest thesis (USP, 2023)",
        "idea": "Require multi-feature vote confluence before entry.",
    },
    "paper_causal_impulse": {
        "paper": "Japanese causal-inference crypto signal studies (2025)",
        "idea": "Impulse continuation gate using directional lag agreement.",
    },
    "paper_onchain_lstm_regime": {
        "paper": "Korean on-chain/LSTM market regime papers (2021-2025)",
        "idea": "Regime filter using trend persistence + flow momentum proxies.",
    },
    "paper_swing_cn_trend_timing": {
        "paper": "China (JSSMS, 2023, DOI:10.12341/jssms22863)",
        "idea": "Trend-timing swing entry from medium-horizon momentum and persistent regime.",
    },
    "paper_scalp_jp_causal_ofi": {
        "paper": "Japan (JSAI SIG, 2025, DOI:10.11517/jsaisigtwo.2025.BI-027_16) + OFI microstructure",
        "idea": "Short-horizon causal impulse and flow-aligned scalping gate.",
    },
    "paper_swing_tr_rsi_sma_rf": {
        "paper": "Turkey (DEUSOSBIL, 2025, DOI:10.16953/deusosbil.1644348)",
        "idea": "RSI/SMA-confirmed swing continuation with ML-style directional filtering.",
    },
    "paper_intraday_rf_br": {
        "paper": "Brazil (USP, 2023, DOI:10.11606/D.12.2023.tde-04092023-191410)",
        "idea": "Intraday random-forest style direction votes for both long and short timing.",
    },
    "paper_macro_trend_follow": {
        "paper": "Cross-asset trend-following and regime-switching literature",
        "idea": "Trade only in persistent macro trend direction; avoid counter-trend entries.",
    },
    "paper_adaptive_trend_follow": {
        "paper": "AdaptiveTrend (arXiv:2602.11708)",
        "idea": "Trend-following with volatility-aware regime gating and dynamic trailing stops.",
    },
    "paper_dynamic_grid": {
        "paper": "Dynamic Grid Trading (arXiv:2506.11921)",
        "idea": "Range-regime grid/mean-reversion entries with adaptive resets.",
    },
    "paper_entropy_regime_blend": {
        "paper": "Regime-switching + trend/mean-reversion blend literature",
        "idea": "Blend trend and mean-reversion edges using ADX/CHOP volatility-state routing.",
    },
    "paper_global_diversity_combo_2024_2026": {
        "paper": "Recent global crypto-trading papers (2024-2026)",
        "idea": "Hybrid trend/range/causal votes with RSI-SMA style confirmations and extrema-aware entries.",
    },
    "paper_ru_ml_ma": {
        "paper": "RU ML/MA strategy (DOI:10.33693/2313-223X-2024-11-2-11-21)",
        "idea": "MA-cross + classification-inspired filtering for entry timing.",
    },
}


def _cli_flag_provided(flag: str) -> bool:
    for token in sys.argv[1:]:
        if token == flag or token.startswith(f"{flag}="):
            return True
    return False


def _resolve_execution_settings(args: argparse.Namespace, symbol: str) -> Dict[str, Any]:
    profile = str(args.execution_profile).strip().lower()
    if profile not in EXECUTION_PROFILES:
        raise ValueError(f"Unknown --execution-profile: {profile}")

    fees_bps = float(args.fees_bps)
    slippage_bps = float(args.slippage_bps)
    market_fill = str(args.market_fill)
    include_snapshots = bool(args.include_snapshots) if args.include_snapshots is not None else False

    overrides: Dict[str, bool] = {
        "fees_bps": False,
        "slippage_bps": False,
        "market_fill": False,
        "include_snapshots": False,
    }
    notes: List[str] = []
    profile_spec = EXECUTION_PROFILES[profile]

    if profile != "manual":
        explicit_fees = _cli_flag_provided("--fees-bps")
        explicit_slippage = _cli_flag_provided("--slippage-bps")
        explicit_market_fill = _cli_flag_provided("--market-fill")
        explicit_include_snapshots = args.include_snapshots is not None

        if not explicit_fees:
            fees_bps = float(profile_spec.get("fees_bps", fees_bps))
            overrides["fees_bps"] = True
        if not explicit_slippage:
            slippage_map = profile_spec.get("symbol_slippage_bps", {})
            slippage_bps = float(slippage_map.get(symbol, profile_spec.get("default_slippage_bps", slippage_bps)))
            overrides["slippage_bps"] = True
        if not explicit_market_fill:
            market_fill = str(profile_spec.get("market_fill", market_fill))
            overrides["market_fill"] = True
        if not explicit_include_snapshots:
            include_snapshots = bool(profile_spec.get("include_snapshots", include_snapshots))
            overrides["include_snapshots"] = True

        profile_note = str(profile_spec.get("notes", "")).strip()
        if profile_note:
            notes.append(profile_note)

    return {
        "profile": profile,
        "fees_bps": float(fees_bps),
        "slippage_bps": float(slippage_bps),
        "market_fill": str(market_fill),
        "include_snapshots": bool(include_snapshots),
        "overrides": overrides,
        "notes": notes,
    }


def _discover_days(symbol: str) -> List[str]:
    settings = load_settings()
    base = Path(settings.lake_root) / "dataset=trades" / f"symbol={symbol}"
    if not base.exists():
        raise FileNotFoundError(f"Missing trades path: {base}")
    days = sorted(
        p.name.split("date=", 1)[1]
        for p in base.glob("date=*")
        if p.is_dir() and p.name.startswith("date=")
    )
    if not days:
        raise FileNotFoundError(f"No date partitions found under {base}")
    return days


def _load_bars(symbol: str, tf: str, start_day: str, end_day: str) -> pd.DataFrame:
    settings = load_settings()
    bars, _ = load_market_bars(
        settings.cache_root,
        settings.lake_root,
        symbol,
        tf,
        start_day,
        end_day,
    )
    if bars.is_empty():
        raise FileNotFoundError(f"No bars found for {symbol} {tf} {start_day} -> {end_day}")
    df = bars.to_pandas().sort_values("ts").reset_index(drop=True)
    if df.empty:
        raise ValueError("Loaded bars are empty after conversion to pandas")
    return df


def _build_strategy_configs(
    *,
    sizing_mode: str,
    bars: pd.DataFrame,
    leverage_multiplier: float,
    base_notional_usd: float,
    nn_notional_mult: float,
    lasso_notional_mult: float,
    include_research_copies: bool = False,
) -> Tuple[List[StrategyConfig], PositionSizingConfig]:
    # Only for display: the quantities at the first price. With a fixed notional every entry is
    # sized by the price of the bar that decides it, not by a price from the whole history.
    first_close = float(pd.to_numeric(bars["close"], errors="coerce").dropna().iloc[0])
    if not np.isfinite(first_close) or first_close <= 0.0:
        first_close = 1.0

    mode = str(sizing_mode).strip().lower()
    if mode == "fixed_notional":
        micro_qty = float(base_notional_usd / first_close)
        nn_qty = float((base_notional_usd * nn_notional_mult) / first_close)
        lasso_qty = float((base_notional_usd * lasso_notional_mult) / first_close)
    else:
        micro_qty = float(0.01 * leverage_multiplier)
        nn_qty = float(0.03 * leverage_multiplier)
        lasso_qty = float(0.03 * leverage_multiplier)

    cfgs = [
        StrategyConfig(
            name="explainable_microstructure_2602_00776",
            score_kind="micro",
            qty=micro_qty,
            stop_loss_pct=0.012,
        ),
        StrategyConfig(
            name="nn_trading_1007_s00500_025_10980_7",
            score_kind="nn",
            qty=nn_qty,
            stop_loss_pct=0.018,
        ),
        StrategyConfig(
            name="lasso_factor_1016_s0275531926000255",
            score_kind="lasso",
            qty=lasso_qty,
            stop_loss_pct=0.02,
        ),
    ]
    if bool(include_research_copies):
        cfgs.extend(
            [
                StrategyConfig(
                    name="explainable_microstructure_research_v2",
                    score_kind="micro_v2",
                    qty=micro_qty,
                    stop_loss_pct=0.012,
                ),
                StrategyConfig(
                    name="nn_trading_research_v2",
                    score_kind="nn_v2",
                    qty=nn_qty,
                    stop_loss_pct=0.018,
                ),
            ]
        )
    if mode == "fixed_notional":
        for cfg in cfgs:
            cfg.notional_usd = cfg.qty * first_close
    sizing = PositionSizingConfig(
        mode=mode,
        reference_price=float(first_close),
        base_notional_usd=float(base_notional_usd),
        nn_notional_mult=float(nn_notional_mult),
        lasso_notional_mult=float(lasso_notional_mult),
        leverage_multiplier=float(leverage_multiplier),
    )
    return cfgs, sizing
