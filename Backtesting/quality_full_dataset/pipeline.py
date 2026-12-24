from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple
import json
import math
import numpy as np
import pandas as pd
from .shared import EXECUTION_PROFILES, PAPER_ENTRY_METHOD_LIBRARY, REPO_ROOT, RESULTS_DIR, ROOT, StrategyConfig, _build_strategy_configs, _discover_days, _load_bars, _resolve_execution_settings, argparse, parse_tf_to_ms
from .features import _assert_no_label_leakage, _build_entry_context, _build_feature_frame, _build_labels
from .entry_methods import _all_entry_methods_for_score_kind, _default_entry_methods_for_score_kind, _direction_candidates_for_score_kind, _risk_overlay_profiles_for_score_kind
from .scoring import _score_lasso_factor, _score_lasso_factor_walkforward, _score_microstructure, _score_microstructure_research_v2, _score_nn_style, _score_nn_style_research_v2
from .quality_search import _apply_macro_bias_postfilter, _optimize_quality_positions
from .walkforward import _build_walkforward_positions
from .reporting import _advanced_stats, _assign_loss_reasons, _day_trade_report
from .execution import _plot_equity_and_entries, _run_chunked_strategy


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run quality-filtered event-driven full-dataset strategy backtests with loss diagnostics and optional walk-forward validation."
    )
    parser.add_argument(
        "--run-dir",
        default="",
        help="Existing run directory to resume into (default: create new timestamped directory).",
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Skip strategy execution if result/loss files already exist in run dir.",
    )
    parser.add_argument(
        "--strategies",
        nargs="*",
        default=[],
        help="Optional strategy names to run. Default runs all three.",
    )
    parser.add_argument(
        "--validation-mode",
        choices=("insample", "walkforward"),
        default="walkforward",
        help="insample: optimize on full dataset; walkforward: tune on trailing train days and trade next day.",
    )
    parser.add_argument(
        "--lookback-days",
        type=int,
        default=21,
        help="Walk-forward trailing train window size in days.",
    )
    parser.add_argument(
        "--min-train-days",
        type=int,
        default=10,
        help="Walk-forward warmup days before first tradable day.",
    )
    parser.add_argument(
        "--warmup-bootstrap-bars",
        type=int,
        default=240,
        help="During warmup days, fit on first N bars and trade remaining bars causally (0 disables).",
    )
    parser.add_argument(
        "--train-min-trades",
        type=int,
        default=80,
        help="Upper bound used by dynamic walk-forward minimum trade filter.",
    )
    parser.add_argument(
        "--train-max-trades",
        type=int,
        default=9000,
        help="Maximum trade filter during train-window optimization.",
    )
    parser.add_argument(
        "--min-day-trades",
        type=int,
        default=11,
        help="Hard per-day minimum trade target enforced on generated daily positions (0 disables).",
    )
    parser.add_argument(
        "--min-day-trade-coverage",
        type=float,
        default=1.0,
        help="Minimum train-window day coverage for min-day-trades during optimization (0-1).",
    )
    parser.add_argument(
        "--fees-bps",
        type=float,
        default=0.0,
        help="Replay fee in bps.",
    )
    parser.add_argument(
        "--slippage-bps",
        type=float,
        default=0.0,
        help="Additional slippage in bps on fills.",
    )
    parser.add_argument(
        "--market-fill",
        choices=("mid", "top", "depth"),
        default="mid",
        help="Replay market fill model.",
    )
    parser.add_argument(
        "--include-snapshots",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Include orderbook snapshots in replay (higher realism and compute cost).",
    )
    parser.add_argument(
        "--execution-profile",
        choices=tuple(EXECUTION_PROFILES.keys()),
        default="manual",
        help=(
            "Execution-cost preset. "
            "Use `binance_um_vip0_taker` or `binance_um_vip0_taker_bnb` for realistic USD-M taker assumptions."
        ),
    )
    parser.add_argument(
        "--entry-method-scope",
        choices=("core", "all"),
        default="core",
        help="core: faster curated paper-entry subset per strategy; all: full paper-entry library search.",
    )
    parser.add_argument(
        "--param-search-level",
        choices=("fast", "standard", "exhaustive"),
        default="standard",
        help="Parameter grid breadth for threshold/hold/asymmetry/target-long-share optimization.",
    )
    parser.add_argument(
        "--optimize-target",
        choices=("balanced", "profit"),
        default="balanced",
        help="Optimization target: balanced risk/return objective or profit-first objective.",
    )
    parser.add_argument(
        "--bar-interval",
        default="1m",
        help="Bar interval used for feature generation and replay (for example: 1m, 5m, 15m).",
    )
    parser.add_argument(
        "--symbol",
        default="BTCUSDT",
        help="Futures symbol (for example: BTCUSDT, ETHUSDT, SOLUSDT).",
    )
    parser.add_argument(
        "--start-day",
        default="",
        help="Optional inclusive dataset start day (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--end-day",
        default="",
        help="Optional inclusive dataset end day (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--position-sizing-mode",
        choices=("fixed_notional", "fixed_coin"),
        default="fixed_notional",
        help=(
            "fixed_notional: derive qty from symbol price so position notional is comparable across coins; "
            "fixed_coin: legacy fixed coin units."
        ),
    )
    parser.add_argument(
        "--base-notional-usd",
        type=float,
        default=10_000.0,
        help="Base USD notional used for micro strategy when --position-sizing-mode fixed_notional.",
    )
    parser.add_argument(
        "--nn-notional-mult",
        type=float,
        default=3.0,
        help="Multiplier applied to base notional for NN strategy in fixed_notional mode.",
    )
    parser.add_argument(
        "--lasso-notional-mult",
        type=float,
        default=3.0,
        help="Multiplier applied to base notional for Lasso strategy in fixed_notional mode.",
    )
    parser.add_argument(
        "--enable-research-copies",
        action="store_true",
        help=(
            "Add strategy copies (`explainable_microstructure_research_v2`, `nn_trading_research_v2`) "
            "so experiments do not modify baseline strategy variants."
        ),
    )
    parser.add_argument(
        "--stop-loss-override",
        nargs="*",
        default=[],
        help=(
            "Optional per-strategy stop loss override as name=value, e.g. "
            "nn_trading_1007_s00500_025_10980_7=0.015"
        ),
    )
    args = parser.parse_args()

    symbol = str(args.symbol).upper().strip()
    bar_interval = str(args.bar_interval).strip().lower()
    tf_ms = int(parse_tf_to_ms(bar_interval))
    if tf_ms <= 0:
        raise ValueError(f"Invalid --bar-interval value: {bar_interval}")
    execution_cfg = _resolve_execution_settings(args, symbol)
    fees_bps = float(execution_cfg["fees_bps"])
    slippage_bps = float(execution_cfg["slippage_bps"])
    market_fill = str(execution_cfg["market_fill"])
    include_snapshots = bool(execution_cfg["include_snapshots"])
    leverage_multiplier = 100.0
    max_leverage = 100.0

    print(
        "[execution] profile={} fees_bps={:.4f} slippage_bps={:.4f} market_fill={} include_snapshots={}".format(
            str(execution_cfg["profile"]),
            float(fees_bps),
            float(slippage_bps),
            str(market_fill),
            bool(include_snapshots),
        ),
        flush=True,
    )
    if execution_cfg.get("notes"):
        print("[execution] notes={}".format(" | ".join(str(x) for x in execution_cfg["notes"])), flush=True)
    if execution_cfg.get("overrides"):
        print("[execution] preset_overrides={}".format(execution_cfg["overrides"]), flush=True)

    all_days = _discover_days(symbol)
    start_day = str(args.start_day).strip() or all_days[0]
    end_day = str(args.end_day).strip() or all_days[-1]
    days = [d for d in all_days if start_day <= d <= end_day]
    if not days:
        raise ValueError(
            f"No available days for {symbol} in requested range {start_day} -> {end_day}; "
            f"available range is {all_days[0]} -> {all_days[-1]}"
        )
    start_day = days[0]
    end_day = days[-1]
    start_ts = f"{start_day}T00:00:00+00:00"
    end_ts = f"{end_day}T23:59:59+00:00"

    bars = _load_bars(symbol, bar_interval, start_day, end_day)
    feat = _build_feature_frame(bars)
    labels = _build_labels(bars)
    fwd_ret = labels["ret_fwd_1"].to_numpy(dtype=float)
    # Pre-run leakage canary: abort if any feature encodes the forward return.
    _assert_no_label_leakage(feat, fwd_ret)
    entry_context = _build_entry_context(feat)
    bars_per_day = 86_400_000.0 / float(tf_ms)
    ann_factor = float(math.sqrt(365.0 * bars_per_day))
    ts_all = feat["ts"].to_numpy(dtype=np.int64)
    day_keys = pd.to_datetime(ts_all, unit="ms", utc=True).strftime("%Y-%m-%d").to_numpy()

    if args.run_dir:
        run_dir = Path(args.run_dir)
        if not run_dir.is_absolute():
            if run_dir.parts and run_dir.parts[0].lower() == "backtesting":
                run_dir = (REPO_ROOT / run_dir).resolve()
            else:
                run_dir = (ROOT / run_dir).resolve()
    else:
        run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        run_dir = RESULTS_DIR / f"quality_trades_full_dataset_event_100x_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    strategy_configs, sizing_cfg = _build_strategy_configs(
        sizing_mode=str(args.position_sizing_mode),
        bars=bars,
        leverage_multiplier=float(leverage_multiplier),
        base_notional_usd=float(max(args.base_notional_usd, 1.0)),
        nn_notional_mult=float(max(args.nn_notional_mult, 0.1)),
        lasso_notional_mult=float(max(args.lasso_notional_mult, 0.1)),
        include_research_copies=bool(args.enable_research_copies),
    )
    print(
        "[sizing] mode={} ref_price={:.6f} base_notional_usd={:.2f} nn_mult={:.4f} lasso_mult={:.4f}".format(
            sizing_cfg.mode,
            float(sizing_cfg.reference_price),
            float(sizing_cfg.base_notional_usd),
            float(sizing_cfg.nn_notional_mult),
            float(sizing_cfg.lasso_notional_mult),
        ),
        flush=True,
    )
    print(
        "[sizing] derived_qty={}".format({cfg.name: float(cfg.qty) for cfg in strategy_configs}),
        flush=True,
    )
    stop_loss_overrides: Dict[str, float] = {}
    for item in args.stop_loss_override:
        raw = str(item).strip()
        if "=" not in raw:
            continue
        name, val = raw.split("=", 1)
        name = name.strip()
        try:
            stop_loss_overrides[name] = float(val.strip())
        except ValueError:
            continue
    if stop_loss_overrides:
        for i, cfg in enumerate(strategy_configs):
            if cfg.name in stop_loss_overrides:
                strategy_configs[i] = StrategyConfig(
                    name=cfg.name,
                    score_kind=cfg.score_kind,
                    qty=cfg.qty,
                    stop_loss_pct=float(stop_loss_overrides[cfg.name]),
                    notional_usd=cfg.notional_usd,
                )
    if args.strategies:
        selected = set(args.strategies)
        strategy_configs = [cfg for cfg in strategy_configs if cfg.name in selected]
        if not strategy_configs:
            raise ValueError(f"No strategy matched --strategies {sorted(selected)}")

    rows: List[Dict[str, Any]] = []
    details: List[Dict[str, Any]] = []

    for cfg in strategy_configs:
        result_json = run_dir / f"{cfg.name}_result.json"
        loss_json = run_dir / f"{cfg.name}_loss_trades.json"
        analysis_json = run_dir / f"{cfg.name}_loss_analysis.json"
        if args.skip_existing and result_json.exists() and loss_json.exists() and analysis_json.exists():
            print(f"[{cfg.name}] reusing existing results from {run_dir}", flush=True)
            result = json.loads(result_json.read_text(encoding="utf-8"))
            loss_analysis = json.loads(analysis_json.read_text(encoding="utf-8"))
            metrics = result.get("metrics", {})
            trades = result.get("trades", [])
            adv = _advanced_stats(
                daily_returns=[float(d.get("total_return", 0.0)) for d in result.get("day_logs", []) if not d.get("skipped")],
                trades=trades,
                equity_points=result.get("equity", []),
            )
            day_trade_report = _day_trade_report(result.get("day_logs", []), int(max(args.min_day_trades, 0)))
            row = {
                "strategy": cfg.name,
                "window_start": start_ts,
                "window_end": end_ts,
                "total_return": float(metrics.get("total_return", 0.0)),
                "sharpe": float(metrics.get("sharpe", 0.0)),
                "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
                "profit_factor": float(metrics.get("profit_factor", 0.0)),
                "trade_count": int(len(trades)),
                "events_processed": int(result.get("events_processed", 0)),
                "result_file": str(result_json),
                "loss_analysis_file": str(analysis_json),
                "loss_detail_file": str(loss_json),
                "losing_trade_rate": float(loss_analysis.get("losing_trade_rate", 0.0)),
                "sortino_daily": float(adv.get("sortino_daily", 0.0)),
                "calmar": float(adv.get("calmar", 0.0)),
                "var95": float(adv.get("var95", 0.0)),
                "cvar95": float(adv.get("cvar95", 0.0)),
                "min_day_trade_count": int(day_trade_report.get("min_trade_count", 0)),
                "day_trade_coverage_ge_target": float(day_trade_report.get("coverage_ge_target", 0.0)),
            }
            rows.append(row)
            details.append(
                {
                    "strategy": cfg.name,
                    "score_meta": {"reused_existing": True},
                    "optimization": result.get("strategy_params", {}).get("quality_params", {}),
                    "strategy_params": {
                        "stop_loss_pct": cfg.stop_loss_pct,
                        "qty": float(cfg.qty),
                        "position_sizing_mode": sizing_cfg.mode,
                        "reference_price": float(sizing_cfg.reference_price),
                        "reused_existing": True,
                    },
                    "chunking": {
                        "day_count": int(len(days)),
                        "active_days": int(
                            sum(1 for dlog in result.get("day_logs", []) if not dlog.get("skipped"))
                        ),
                        "daily_returns_count": int(len(result.get("day_logs", []))),
                    },
                    "loss_analysis": loss_analysis,
                    "advanced_stats": adv,
                    "day_trade_report": day_trade_report,
                    "result_file": str(result_json),
                }
            )
            continue

        if cfg.score_kind == "micro":
            score, score_meta = _score_microstructure(feat)
        elif cfg.score_kind == "micro_v2":
            score, score_meta = _score_microstructure_research_v2(feat)
        elif cfg.score_kind == "nn":
            score, score_meta = _score_nn_style(feat)
        elif cfg.score_kind == "nn_v2":
            score, score_meta = _score_nn_style_research_v2(feat)
        elif cfg.score_kind == "lasso":
            if args.validation_mode == "walkforward":
                score, score_meta = _score_lasso_factor_walkforward(
                    feat,
                    fwd_ret,
                    day_keys=day_keys,
                    days=days,
                    lookback_days=int(args.lookback_days),
                    min_train_days=int(args.min_train_days),
                )
            else:
                score, score_meta = _score_lasso_factor(feat, fwd_ret)
        else:
            raise ValueError(f"Unknown score kind: {cfg.score_kind}")
        direction_candidates = _direction_candidates_for_score_kind(cfg.score_kind)
        is_low_tf = bar_interval in {"1m", "5m"}
        is_micro_family = cfg.score_kind in {"micro", "micro_v2"}
        is_nn_family = cfg.score_kind in {"nn", "nn_v2"}

        if args.validation_mode == "walkforward":
            wf_min_trades = int(args.train_min_trades)
            wf_max_trades = int(args.train_max_trades)
            wf_quantiles: List[float] | None = None
            wf_holds: List[int] | None = None
            wf_entry_methods = (
                _all_entry_methods_for_score_kind(cfg.score_kind)
                if args.entry_method_scope == "all"
                else _default_entry_methods_for_score_kind(cfg.score_kind)
            )
            wf_risk_overlays = _risk_overlay_profiles_for_score_kind(cfg.score_kind)
            wf_asymmetry_profiles: List[Tuple[float, float]] = [(1.0, 1.0)]
            wf_target_long_shares: List[float] | None = [0.50]
            target_long_share = 0.50
            if args.param_search_level == "standard":
                wf_asymmetry_profiles = [(1.0, 1.0), (0.95, 1.05)]
            elif args.param_search_level == "exhaustive":
                wf_asymmetry_profiles = [(1.0, 1.0), (0.95, 1.05), (1.05, 0.95)]
            if is_micro_family:
                wf_min_trades = min(wf_min_trades, 50)
                wf_max_trades = min(wf_max_trades, 2500)
                wf_quantiles = [0.80]
                wf_holds = [5]
                target_long_share = 0.52
                wf_target_long_shares = [0.52]
                if args.param_search_level == "fast":
                    wf_risk_overlays = [wf_risk_overlays[0]]
                if args.param_search_level == "standard":
                    wf_quantiles = [0.74, 0.80, 0.84]
                    wf_holds = [3, 5]
                    wf_target_long_shares = [0.50, 0.52]
                elif args.param_search_level == "exhaustive":
                    wf_quantiles = [0.70, 0.74, 0.78, 0.82, 0.86]
                    wf_holds = [2, 3, 5, 8]
                    wf_target_long_shares = [0.48, 0.52, 0.56]
            elif is_nn_family:
                wf_quantiles = [0.84]
                wf_holds = [8]
                if args.param_search_level == "fast":
                    wf_risk_overlays = [wf_risk_overlays[0]]
                target_long_share = 0.50
                wf_target_long_shares = [0.50]
                if args.param_search_level == "standard":
                    wf_quantiles = [0.78, 0.86]
                    wf_holds = [5, 8, 12]
                    wf_target_long_shares = [0.48, 0.50, 0.52]
                elif args.param_search_level == "exhaustive":
                    wf_quantiles = [0.72, 0.78, 0.84, 0.90]
                    wf_holds = [5, 8, 12, 16]
                    wf_target_long_shares = [0.45, 0.50, 0.55]
            if is_low_tf:
                if is_micro_family:
                    trend_methods = [
                        "paper_macro_trend_follow",
                        "paper_adaptive_trend_follow",
                        "paper_global_diversity_combo_2024_2026",
                        "paper_2602_ofi_regime",
                        "paper_causal_impulse",
                        "paper_intraday_rf_br",
                        "paper_ru_ml_ma",
                    ]
                else:
                    trend_methods = [
                        "paper_macro_trend_follow",
                        "paper_adaptive_trend_follow",
                        "paper_global_diversity_combo_2024_2026",
                        "paper_soft_nn_confidence",
                        "paper_ru_ml_ma",
                    ]
                if is_micro_family and bar_interval == "5m":
                    trend_methods = trend_methods + [
                        "paper_dynamic_grid",
                        "paper_rsi_sma_reversal",
                    ]
                elif is_nn_family and bar_interval == "5m":
                    trend_methods = trend_methods + ["paper_dynamic_grid"]
                wf_entry_methods = [m for m in wf_entry_methods if m in trend_methods] or trend_methods
                wf_risk_overlays = [
                    {"name": "shock_guard"},
                    {"name": "tfin_guard"},
                    {"name": "dd_strict_restart"},
                ]
                if bar_interval == "1m":
                    wf_quantiles = [0.88, 0.92]
                    wf_holds = [20, 30]
                else:
                    wf_quantiles = [0.90, 0.94]
                    wf_holds = [12, 20]
                wf_asymmetry_profiles = [(0.85, 2.40), (0.90, 3.00)]
                target_long_share = 0.70
                wf_target_long_shares = [0.60, 0.70, 0.80]
                if is_micro_family and bar_interval == "1m":
                    wf_entry_methods = ["paper_macro_trend_follow", "paper_adaptive_trend_follow"]
                    wf_quantiles = [0.94, 0.97]
                    wf_holds = [30, 45]
                    wf_asymmetry_profiles = [(0.75, 6.00), (0.80, 8.00)]
                    target_long_share = 0.88
                    wf_target_long_shares = [0.82, 0.90, 0.96]
                elif is_micro_family and bar_interval == "5m":
                    wf_quantiles = [0.92, 0.96]
                    wf_holds = [16, 24]
                    wf_asymmetry_profiles = [(0.80, 8.00), (0.85, 12.00)]
                    target_long_share = 0.90
                    wf_target_long_shares = [0.82, 0.90, 0.96]
                if is_nn_family:
                    if bar_interval == "1m":
                        wf_quantiles = [0.94, 0.97]
                        wf_holds = [30, 45]
                        wf_asymmetry_profiles = [(0.80, 4.00), (0.85, 6.00)]
                        target_long_share = 0.85
                        wf_target_long_shares = [0.75, 0.85, 0.92]
                    else:
                        wf_quantiles = [0.92, 0.96]
                        wf_holds = [16, 24]
                        wf_asymmetry_profiles = [(0.80, 10.00), (0.85, 14.00)]
                        target_long_share = 0.92
                        wf_target_long_shares = [0.86, 0.92, 0.97]
            size_with_confidence = cfg.score_kind in {"micro", "nn", "micro_v2", "nn_v2"}
            wf = _build_walkforward_positions(
                score=score,
                fwd_ret=fwd_ret,
                day_keys=day_keys,
                days=days,
                ann_factor=ann_factor,
                lookback_days=int(args.lookback_days),
                min_train_days=int(args.min_train_days),
                min_trades=wf_min_trades,
                max_trades=wf_max_trades,
                size_with_confidence=bool(size_with_confidence),
                quantiles=wf_quantiles,
                holds=wf_holds,
                entry_context=entry_context,
                entry_methods=wf_entry_methods,
                asymmetry_profiles=wf_asymmetry_profiles,
                target_long_share=float(target_long_share),
                target_long_shares=wf_target_long_shares,
                risk_overlays=wf_risk_overlays,
                warmup_bootstrap_bars=int(args.warmup_bootstrap_bars),
                min_day_trades=max(0, int(args.min_day_trades)),
                min_day_trade_coverage=float(np.clip(args.min_day_trade_coverage, 0.0, 1.0)),
                directions=direction_candidates,
                optimize_target=str(args.optimize_target),
                bars_per_day=int(round(bars_per_day)),
            )
            pos_to_trade = _apply_macro_bias_postfilter(
                position=wf["position"],
                day_keys=day_keys,
                entry_context=entry_context,
                bar_interval=bar_interval,
                score_kind=cfg.score_kind,
            )
            tuning_logs = wf["tuning_logs"]
            wf_meta = wf["meta"]
            tuned = [r for r in tuning_logs if not r.get("skipped") and "params" in r]
            thresholds = [float(r["params"]["threshold"]) for r in tuned]
            holds = [int(r["params"]["hold_bars"]) for r in tuned]
            directions = [float(r["params"]["direction"]) for r in tuned]
            long_mults = [float(r["params"].get("long_threshold_mult", 1.0)) for r in tuned]
            short_mults = [float(r["params"].get("short_threshold_mult", 1.0)) for r in tuned]
            target_ls_values = [float(r["params"].get("target_long_share", target_long_share)) for r in tuned]
            method_counts: Dict[str, int] = {}
            for r in tuned:
                m = str(r["params"].get("entry_method", "baseline_score"))
                method_counts[m] = method_counts.get(m, 0) + 1
            overlay_counts: Dict[str, int] = {}
            for r in tuned:
                ov = str(r["params"].get("risk_overlay", {}).get("name", "none"))
                overlay_counts[ov] = overlay_counts.get(ov, 0) + 1
            risk_sortino = [
                float(r["params"].get("risk_stats", {}).get("sortino", 0.0))
                for r in tuned
                if isinstance(r["params"].get("risk_stats", {}), dict)
            ]
            risk_calmar = [
                float(r["params"].get("risk_stats", {}).get("calmar", 0.0))
                for r in tuned
                if isinstance(r["params"].get("risk_stats", {}), dict)
            ]
            representative_params = {
                "validation_mode": "walkforward",
                "param_search_level": str(args.param_search_level),
                "optimize_target": str(args.optimize_target),
                "walkforward_meta": wf_meta,
                "trained_days": int(len(tuned)),
                "direction_mean": float(np.mean(directions)) if directions else 0.0,
                "threshold_median": float(np.median(thresholds)) if thresholds else float(np.quantile(np.abs(score), 0.90)),
                "hold_bars_median": int(np.median(holds)) if holds else 20,
                "long_threshold_mult_median": float(np.median(long_mults)) if long_mults else 1.0,
                "short_threshold_mult_median": float(np.median(short_mults)) if short_mults else 1.0,
                "target_long_share_median": float(np.median(target_ls_values)) if target_ls_values else float(target_long_share),
                "risk_sortino_median": float(np.median(risk_sortino)) if risk_sortino else 0.0,
                "risk_calmar_median": float(np.median(risk_calmar)) if risk_calmar else 0.0,
                "entry_method_day_counts": method_counts,
                "risk_overlay_day_counts": overlay_counts,
                "size_with_confidence": bool(size_with_confidence),
                "quantiles": wf_quantiles,
                "holds": wf_holds,
                "entry_methods": wf_entry_methods,
                "risk_overlays": wf_risk_overlays,
                "asymmetry_profiles": wf_asymmetry_profiles,
                "target_long_share": float(target_long_share),
                "target_long_shares": wf_target_long_shares,
                "day_tuning_logs": tuning_logs,
            }
            loss_threshold = float(representative_params["threshold_median"])
            loss_hold_bars = int(representative_params["hold_bars_median"])
        else:
            size_with_confidence = cfg.score_kind in {"micro", "nn", "micro_v2", "nn_v2"}
            insample_quantiles: List[float] | None = None
            insample_holds: List[int] | None = None
            insample_entry_methods = (
                _all_entry_methods_for_score_kind(cfg.score_kind)
                if args.entry_method_scope == "all"
                else _default_entry_methods_for_score_kind(cfg.score_kind)
            )
            insample_risk_overlays = _risk_overlay_profiles_for_score_kind(cfg.score_kind)
            insample_asymmetry_profiles: List[Tuple[float, float]] = [(1.0, 1.0), (0.95, 1.05), (1.05, 0.95)]
            insample_target_long_shares: List[float] | None = [0.50]
            target_long_share = 0.50
            if cfg.score_kind in {"micro", "micro_v2"}:
                insample_quantiles = [0.75, 0.80, 0.85]
                insample_holds = [3, 5, 8]
                target_long_share = 0.52
                insample_target_long_shares = [0.50, 0.52, 0.55]
                if args.param_search_level == "fast":
                    insample_quantiles = [0.80]
                    insample_holds = [5]
                    insample_asymmetry_profiles = [(1.0, 1.0)]
                    insample_target_long_shares = [0.52]
                elif args.param_search_level == "exhaustive":
                    insample_quantiles = [0.68, 0.72, 0.76, 0.80, 0.85]
                    insample_holds = [2, 3, 5, 8, 12]
                    insample_target_long_shares = [0.48, 0.52, 0.56]
            elif cfg.score_kind in {"nn", "nn_v2"}:
                insample_quantiles = [0.75, 0.80, 0.85]
                insample_holds = [3, 5, 8, 12]
                insample_asymmetry_profiles = [(1.0, 1.0), (0.95, 1.05), (1.05, 0.95), (0.90, 1.10)]
                insample_risk_overlays = [insample_risk_overlays[0]]
                insample_target_long_shares = [0.45, 0.50, 0.55]
                if args.param_search_level == "fast":
                    insample_quantiles = [0.80]
                    insample_holds = [5]
                    insample_asymmetry_profiles = [(1.0, 1.0)]
                    insample_target_long_shares = [0.50]
                elif args.param_search_level == "exhaustive":
                    insample_quantiles = [0.68, 0.72, 0.76, 0.80, 0.85]
                    insample_holds = [2, 3, 5, 8, 12]
                    insample_asymmetry_profiles = [(1.0, 1.0), (0.95, 1.05), (1.05, 0.95)]
            best = _optimize_quality_positions(
                score,
                fwd_ret,
                ann_factor,
                min_trades=120,
                max_trades=9000,
                size_with_confidence=bool(size_with_confidence),
                quantiles=insample_quantiles,
                holds=insample_holds,
                entry_context=entry_context,
                entry_methods=insample_entry_methods,
                asymmetry_profiles=insample_asymmetry_profiles,
                target_long_share=float(target_long_share),
                target_long_shares=insample_target_long_shares,
                risk_overlays=insample_risk_overlays,
                day_keys=day_keys,
                min_day_trades=max(0, int(args.min_day_trades)),
                min_day_trade_coverage=float(np.clip(args.min_day_trade_coverage, 0.0, 1.0)),
                directions=direction_candidates,
                optimize_target=str(args.optimize_target),
            )
            pos_to_trade = best["position"]
            representative_params = {
                "validation_mode": "insample",
                "param_search_level": str(args.param_search_level),
                "optimize_target": str(args.optimize_target),
                "direction": float(best["direction"]),
                "entry_method": str(best["entry_method"]),
                "risk_overlay": best.get("risk_overlay", {"name": "none"}),
                "long_threshold_mult": float(best["long_threshold_mult"]),
                "short_threshold_mult": float(best["short_threshold_mult"]),
                "target_long_share": float(best.get("target_long_share", target_long_share)),
                "quantile": float(best["quantile"]),
                "threshold": float(best["threshold"]),
                "hold_bars": int(best["hold_bars"]),
                "size_with_confidence": bool(size_with_confidence),
                "quantiles": insample_quantiles,
                "holds": insample_holds,
                "entry_methods": insample_entry_methods,
                "risk_overlays": insample_risk_overlays,
                "asymmetry_profiles": insample_asymmetry_profiles,
                "target_long_shares": insample_target_long_shares,
                "vector_trade_count": int(best["trade_count"]),
                "vector_metrics": best["vector_metrics"],
                "risk_stats": best.get("risk_stats", {}),
                "trade_stats": best.get("trade_stats", {}),
            }
            loss_threshold = float(best["threshold"])
            loss_hold_bars = int(best["hold_bars"])

        chunked = _run_chunked_strategy(
            cfg=cfg,
            symbol=symbol,
            days=days,
            feat=feat,
            pos=pos_to_trade,
            score=score,
            best_params=representative_params,
            start_ts=start_ts,
            end_ts=end_ts,
            bar_interval=bar_interval,
            fees_bps=fees_bps,
            max_leverage=max_leverage,
            market_fill=str(market_fill),
            slippage_bps=float(slippage_bps),
            include_snapshots=bool(include_snapshots),
            run_dir=run_dir,
            skip_existing_day_files=bool(args.skip_existing),
        )

        result = chunked["result"]
        result_path = Path(str(chunked["result_path"]))
        trades = result.get("trades", [])
        metrics = result.get("metrics", {})

        loss_analysis, loss_rows = _assign_loss_reasons(
            trades=trades,
            feat=feat,
            score=score,
            threshold=loss_threshold,
            hold_bars=loss_hold_bars,
        )
        loss_json.write_text(json.dumps(loss_rows, indent=2), encoding="utf-8")
        analysis_json.write_text(json.dumps(loss_analysis, indent=2), encoding="utf-8")

        adv_stats = _advanced_stats(
            daily_returns=chunked.get("daily_returns", []),
            trades=trades,
            equity_points=result.get("equity", []),
        )
        day_trade_report = _day_trade_report(chunked.get("day_logs", []), int(max(args.min_day_trades, 0)))

        row = {
            "strategy": cfg.name,
            "window_start": start_ts,
            "window_end": end_ts,
            "total_return": float(metrics.get("total_return", 0.0)),
            "sharpe": float(metrics.get("sharpe", 0.0)),
            "max_drawdown": float(metrics.get("max_drawdown", 0.0)),
            "profit_factor": float(metrics.get("profit_factor", 0.0)),
            "trade_count": int(len(trades)),
            "events_processed": int(chunked.get("events_processed", 0)),
            "result_file": str(result_path),
            "loss_analysis_file": str(analysis_json),
            "loss_detail_file": str(loss_json),
            "losing_trade_rate": float(loss_analysis.get("losing_trade_rate", 0.0)),
            "sortino_daily": float(adv_stats.get("sortino_daily", 0.0)),
        }
        row["calmar"] = float(adv_stats.get("calmar", 0.0))
        row["var95"] = float(adv_stats.get("var95", 0.0))
        row["cvar95"] = float(adv_stats.get("cvar95", 0.0))
        row["min_day_trade_count"] = int(day_trade_report.get("min_trade_count", 0))
        row["day_trade_coverage_ge_target"] = float(day_trade_report.get("coverage_ge_target", 0.0))
        rows.append(row)

        details.append(
            {
                "strategy": cfg.name,
                "score_meta": score_meta,
                "optimization": representative_params,
                "strategy_params": {
                    "stop_loss_pct": cfg.stop_loss_pct,
                    "qty": float(cfg.qty),
                    "position_sizing_mode": sizing_cfg.mode,
                    "reference_price": float(sizing_cfg.reference_price),
                },
                "chunking": {
                    "day_count": int(len(days)),
                    "active_days": int(sum(1 for dlog in chunked["day_logs"] if not dlog.get("skipped"))),
                    "daily_returns_count": int(len(chunked["daily_returns"])),
                },
                "loss_analysis": loss_analysis,
                "advanced_stats": adv_stats,
                "day_trade_report": day_trade_report,
                "result_file": str(result_path),
            }
        )

    plot_prefix = f"quality_full_dataset_{symbol.lower()}_{bar_interval}"
    plot_paths = _plot_equity_and_entries(
        rows,
        RESULTS_DIR / "plots",
        prefix=plot_prefix,
        price_label_symbol=symbol,
    )

    summary = {
        "symbol": symbol,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "mode": (
            "full_dataset_event_driven_quality_filtered_walkforward"
            if args.validation_mode == "walkforward"
            else "full_dataset_event_driven_quality_filtered_insample"
        ),
        "objective": (
            f"walkforward_oos_daily_floor_optimize_{str(args.optimize_target)}"
            if args.validation_mode == "walkforward"
            else f"constrained_insample_daily_floor_optimize_{str(args.optimize_target)}"
        ),
        "validation_mode": str(args.validation_mode),
        "lookback_days": int(args.lookback_days),
        "min_train_days": int(args.min_train_days),
        "warmup_bootstrap_bars": int(args.warmup_bootstrap_bars),
        "min_day_trades": int(max(args.min_day_trades, 0)),
        "min_day_trade_coverage": float(np.clip(args.min_day_trade_coverage, 0.0, 1.0)),
        "param_search_level": str(args.param_search_level),
        "optimize_target": str(args.optimize_target),
        "entry_method_scope": str(args.entry_method_scope),
        "enable_research_copies": bool(args.enable_research_copies),
        "execution_profile": str(execution_cfg["profile"]),
        "execution_profile_overrides": execution_cfg.get("overrides", {}),
        "execution_profile_notes": execution_cfg.get("notes", []),
        "stop_loss_overrides": stop_loss_overrides,
        "dataset_start": start_day,
        "dataset_end": end_day,
        "bar_interval": bar_interval,
        "fees_bps": float(fees_bps),
        "slippage_bps": float(slippage_bps),
        "market_fill": str(market_fill),
        "include_snapshots": bool(include_snapshots),
        "max_leverage": float(max_leverage),
        "leverage_multiplier": float(leverage_multiplier),
        "position_sizing": {
            "mode": sizing_cfg.mode,
            "reference_price": float(sizing_cfg.reference_price),
            "base_notional_usd": float(sizing_cfg.base_notional_usd),
            "nn_notional_mult": float(sizing_cfg.nn_notional_mult),
            "lasso_notional_mult": float(sizing_cfg.lasso_notional_mult),
            "derived_qty": {cfg.name: float(cfg.qty) for cfg in strategy_configs},
        },
        "entry_method_library": PAPER_ENTRY_METHOD_LIBRARY,
        "rows": rows,
        "details": details,
        "plots": plot_paths,
    }

    summary_json = run_dir / "summary.json"
    summary_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    md_lines = [
        f"# Quality-Filtered Full-Dataset Event-Driven Results ({bar_interval}, 100x)",
        "",
        f"- Symbol: `{symbol}`",
        f"- Validation Mode: `{args.validation_mode}`",
        f"- Lookback Days: `{int(args.lookback_days)}`",
        f"- Min Train Days: `{int(args.min_train_days)}`",
        f"- Warmup Bootstrap Bars: `{int(args.warmup_bootstrap_bars)}`",
        f"- Min Day Trades: `{int(max(args.min_day_trades, 0))}`",
        f"- Min Day Trade Coverage: `{float(np.clip(args.min_day_trade_coverage, 0.0, 1.0))}`",
        f"- Param Search Level: `{args.param_search_level}`",
        f"- Optimize Target: `{args.optimize_target}`",
        f"- Entry Method Scope: `{args.entry_method_scope}`",
        f"- Execution Profile: `{execution_cfg['profile']}`",
        f"- Execution Profile Overrides: `{execution_cfg.get('overrides', {})}`",
        f"- Execution Profile Notes: `{execution_cfg.get('notes', [])}`",
        f"- Enable Research Copies: `{bool(args.enable_research_copies)}`",
        f"- Stop-Loss Overrides: `{stop_loss_overrides}`",
        f"- Position Sizing Mode: `{sizing_cfg.mode}`",
        f"- Position Sizing Reference Price: `{float(sizing_cfg.reference_price):.6f}`",
        f"- Position Sizing Base Notional USD: `{float(sizing_cfg.base_notional_usd):.2f}`",
        f"- Position Sizing Multipliers (nn/lasso): `{float(sizing_cfg.nn_notional_mult):.4f}/{float(sizing_cfg.lasso_notional_mult):.4f}`",
        "- Derived Qty by Strategy: `{}`".format(
            {cfg.name: round(float(cfg.qty), 8) for cfg in strategy_configs}
        ),
        f"- Dataset Start: `{start_day}`",
        f"- Dataset End: `{end_day}`",
        f"- Fees (bps): `{float(fees_bps)}`",
        f"- Slippage (bps): `{float(slippage_bps)}`",
        f"- Market Fill: `{market_fill}`",
        f"- Include Snapshots: `{bool(include_snapshots)}`",
        f"- Generated: `{summary['generated_at_utc']}`",
        "",
        "| Strategy | Trades | Sharpe | Sortino | Calmar | Return | Max DD | PF | VaR95 | CVaR95 | Min Day Trades | Day Coverage | Losing Rate |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        md_lines.append(
            "| {strategy} | {trade_count} | {sharpe:.4f} | {sortino_daily:.4f} | {calmar:.4f} | {total_return:.6f} | {max_drawdown:.6f} | {profit_factor:.4f} | {var95:.6f} | {cvar95:.6f} | {min_day_trade_count} | {day_trade_coverage_ge_target:.2%} | {losing_trade_rate:.2%} |".format(
                **row
            )
        )

    md_lines.extend(
        [
            "",
            "## Best Params",
            "",
        ]
    )
    for d in details:
        opt = d.get("optimization", {})
        md_lines.append(f"### {d['strategy']}")
        md_lines.append("")
        md_lines.append(
            "- `direction_mean={:.6f}`, `threshold_median={:.6f}`, `hold_bars_median={}`".format(
                float(opt.get("direction_mean", opt.get("direction", 0.0))),
                float(opt.get("threshold_median", opt.get("threshold", 0.0))),
                int(opt.get("hold_bars_median", opt.get("hold_bars", 0))),
            )
        )
        md_lines.append(
            "- `long_threshold_mult_median={:.4f}`, `short_threshold_mult_median={:.4f}`, `target_long_share_median={:.4f}`".format(
                float(opt.get("long_threshold_mult_median", opt.get("long_threshold_mult", 1.0))),
                float(opt.get("short_threshold_mult_median", opt.get("short_threshold_mult", 1.0))),
                float(opt.get("target_long_share_median", opt.get("target_long_share", 0.5))),
            )
        )
        md_lines.append(
            "- `risk_sortino_median={:.4f}`, `risk_calmar_median={:.4f}`".format(
                float(opt.get("risk_sortino_median", opt.get("risk_stats", {}).get("sortino", 0.0))),
                float(opt.get("risk_calmar_median", opt.get("risk_stats", {}).get("calmar", 0.0))),
            )
        )
        method_counts = opt.get("entry_method_day_counts", {})
        if isinstance(method_counts, dict) and method_counts:
            methods_ranked = sorted(method_counts.items(), key=lambda kv: kv[1], reverse=True)
            md_lines.append(
                "- Entry method day counts: `{}`".format(
                    ", ".join(f"{k}:{v}" for k, v in methods_ranked)
                )
            )
        md_lines.append("")

    md_lines.extend(
        [
            "",
            "## Loss Reasons (Primary) by Strategy",
            "",
        ]
    )
    for d in details:
        md_lines.append(f"### {d['strategy']}")
        md_lines.append("")
        md_lines.append("Advanced Stats:")
        md_lines.append(
            "- `omega={omega:.4f}`, `kelly_fraction={kelly_fraction:.4f}`, `tail_ratio={tail_ratio_p95_p05:.4f}`, `ulcer_index={ulcer_index:.6f}`".format(
                **d["advanced_stats"]
            )
        )
        md_lines.append(
            "- `expectancy_per_trade={expectancy_per_trade:.6f}`, `payoff_ratio={payoff_ratio:.4f}`, `max_consecutive_losses={max_consecutive_losses}`, `max_consecutive_wins={max_consecutive_wins}`".format(
                **d["advanced_stats"]
            )
        )
        md_lines.append(
            "- Day trade floor: `target={target_min_day_trades}`, `min={min_trade_count}`, `median={median_trade_count:.2f}`, `coverage={coverage_ge_target:.2%}`".format(
                **d["day_trade_report"]
            )
        )
        if d["day_trade_report"].get("days_below_target"):
            md_lines.append(
                "- Days below target: `{}`".format(", ".join(d["day_trade_report"]["days_below_target"]))
            )
        md_lines.append("")
        md_lines.append("| Reason | Count | % Losing Trades | Avg Loss PnL |")
        md_lines.append("|---|---:|---:|---:|")
        for r in d["loss_analysis"]["reason_breakdown"]:
            md_lines.append(
                "| {reason} | {count} | {pct_of_losing_trades:.2%} | {avg_loss_pnl:.6f} |".format(**r)
            )
        md_lines.append("")

    md_lines.extend(
        [
            "## Math",
            "",
            "- Sharpe: `S = sqrt(365) * E[r_d] / sigma(r_d)`",
            "- Sortino: `So = sqrt(365) * E[r_d] / sigma(r_d | r_d < 0)`",
            "- Calmar: `Ca = R_total / |MDD|`",
            "- Omega: `Omega(0) = sum(max(r_d,0)) / sum(max(-r_d,0))`",
            "- VaR95 / CVaR95: `VaR95 = Q_0.05(r_d)`, `CVaR95 = E[r_d | r_d <= VaR95]`",
            "- Expectancy per trade: `E[pnl] = p_win*avg_win + (1-p_win)*avg_loss`",
            "- Kelly fraction: `f* = p - (1-p)/b`, where `b = avg_win/|avg_loss|`",
            "",
            "## Plots",
            "",
            f"- Equity curves: `{plot_paths['equity_plot']}`",
            f"- Entries: `{plot_paths['entries_plot']}`",
            "",
        ]
    )

    summary_md = run_dir / "summary.md"
    summary_md.write_text("\n".join(md_lines), encoding="utf-8")

    latest_quality_json = RESULTS_DIR / "latest_quality_trade_summary.json"
    latest_quality_md = RESULTS_DIR / "latest_quality_trade_summary.md"
    latest_quality_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_quality_md.write_text("\n".join(md_lines), encoding="utf-8")

    latest_full_json = RESULTS_DIR / "latest_full_dataset_summary.json"
    latest_full_md = RESULTS_DIR / "latest_full_dataset_summary.md"
    latest_full_json.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    latest_full_md.write_text("\n".join(md_lines), encoding="utf-8")

    print(f"Run directory: {run_dir}")
    print(f"Summary JSON: {summary_json}")
    print(f"Summary MD: {summary_md}")
    print(f"Latest quality JSON: {latest_quality_json}")
    print(f"Latest quality MD: {latest_quality_md}")
    print(f"Equity plot: {plot_paths['equity_plot']}")
    print(f"Entry plot: {plot_paths['entries_plot']}")


if __name__ == "__main__":
    main()
