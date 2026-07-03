from __future__ import annotations

import argparse
import asyncio
import dataclasses
import json
import signal
import sys
import time
from pathlib import Path

import aiohttp
import numpy as np

from ms_sop21.config import AppConfig, attach_paths
from ms_sop21.execution.fill_model import FillModel
from ms_sop21.execution.paper_broker import ClosedTrade, PaperBroker
from ms_sop21.execution.risk import RiskManager
from ms_sop21.journal.logger import JsonlJournal
from ms_sop21.journal.reflection import contribution_report
from ms_sop21.market.event_clock import EventClock
from ms_sop21.market.orderbook import LocalOrderBook
from ms_sop21.microstructure.features import FeatureVectorizer, MicrostructureFeatureEngine
from ms_sop21.microstructure.labels import TripleBarrierLabeler
from ms_sop21.model.calibration import EnsembleWeighter, OnlineBinCalibrator
from ms_sop21.model.drift import DriftDetector, WeightCheckpoint
from ms_sop21.model.online_logistic import OnlineLogisticFTRL
from ms_sop21.strategy.decision import DecisionEngine
from ms_sop21.strategy.paper_heads import PaperStrategyHeads
from ms_sop21.strategy.paper_weighting import resolve_paper_strategy_weights
from ms_sop21.strategy.sop_state_machine import SOPStateMachine
from ms_sop21.ws.client import BinanceCombinedWSClient
from ms_sop21.ws.reconnect import ExponentialBackoff
from ms_sop21.ws.streams import build_combined_url, build_streams


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Microstructure SOP21 online paper engine")
    p.add_argument("--symbol", default="solusdt", help="Binance USD-M symbol, e.g. solusdt")
    p.add_argument("--paper", action="store_true", help="Paper-only mode")
    p.add_argument("--transport", choices=("ws", "rest"), default="ws", help="Market-data transport")
    p.add_argument("--notional", type=float, default=2500.0, help="Per-trade notional in quote currency")
    p.add_argument("--panel_leverage", type=float, default=25.0, help="Display leverage used for panel/risk context")
    p.add_argument("--include_klines", action="store_true", help="Subscribe to 1m/5m kline streams (charting only)")
    p.add_argument("--rest_depth_poll_ms", type=int, default=1500, help="REST mode depth poll interval")
    p.add_argument("--rest_trades_poll_ms", type=int, default=300, help="REST mode aggTrades poll interval")
    p.add_argument("--rest_mark_poll_ms", type=int, default=1000, help="REST mode mark poll interval")
    p.add_argument("--no_auto_weights", action="store_true", help="Disable auto paper-strategy weighting from backtest results")
    p.add_argument("--backtest_summary_json", type=str, default="", help="Override path to backtest summary JSON for auto-weighting")
    p.add_argument("--runtime_seconds", type=int, default=None, help="Optional max runtime")
    return p.parse_args()


async def run(cfg: AppConfig) -> None:
    project_root = Path(__file__).resolve().parents[1]
    cfg = attach_paths(cfg=cfg, project_root=project_root)
    assert cfg.paths is not None

    journal = JsonlJournal(run_dir=cfg.paths.run_dir)
    journal.log_event({"type": "startup", "symbol": cfg.symbol, "run_dir": str(cfg.paths.run_dir)})
    print(
        f"[ms_sop21] starting symbol={cfg.symbol} paper={cfg.paper} transport={cfg.transport} run_dir={cfg.paths.run_dir}",
        flush=True,
    )
    if cfg.transport == "ws":
        print(
            f"[ms_sop21] streams: {', '.join(build_streams(symbol=cfg.symbol, include_klines=cfg.include_klines))}",
            flush=True,
        )
    else:
        print(
            "[ms_sop21] REST endpoints: "
            f"depth={cfg.ws.rest_depth_url} trades={cfg.ws.rest_trades_url} mark={cfg.ws.rest_mark_url}",
            flush=True,
        )
    if cfg.runtime_seconds is None:
        print("[ms_sop21] running continuously; press Ctrl+C to stop", flush=True)
    else:
        print(f"[ms_sop21] runtime_seconds={cfg.runtime_seconds}", flush=True)

    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()

    def _request_stop() -> None:
        if not stop_event.is_set():
            stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _request_stop)
        except NotImplementedError:
            pass

    streams = build_streams(symbol=cfg.symbol, include_klines=cfg.include_klines)
    ws_url = build_combined_url(base_url=cfg.ws.base_url, streams=streams)

    orderbook = LocalOrderBook(
        symbol=cfg.symbol,
        rest_depth_url=cfg.ws.rest_depth_url,
        top_n_levels=cfg.features.top_n_levels,
        depth_near_bps=cfg.features.depth_near_bps,
    )
    clock = EventClock()

    feature_engine = MicrostructureFeatureEngine(
        windows_s=cfg.features.windows_s,
        normalizer_gamma=cfg.features.normalizer_gamma,
        sign_memory_trades=cfg.features.sign_memory_trades,
        hawkes_mu=cfg.features.hawkes_mu,
        hawkes_alpha=cfg.features.hawkes_alpha,
        hawkes_beta=cfg.features.hawkes_beta,
    )
    vectorizer = FeatureVectorizer()

    labeler = TripleBarrierLabeler(horizons_s=cfg.labels.horizons_s)

    weights_info = resolve_paper_strategy_weights(
        project_root=project_root,
        allow_auto=bool(cfg.strategy.auto_weight_from_backtest),
        min_weight_floor=float(cfg.strategy.auto_weight_min_floor),
        summary_path_override=str(cfg.strategy.backtest_summary_json or ""),
        fallback_weights=(
            float(cfg.strategy.paper_head_weight_micro),
            float(cfg.strategy.paper_head_weight_nn),
            float(cfg.strategy.paper_head_weight_lasso),
        ),
    )
    pw = weights_info["weights"]
    print(
        "[ms_sop21] paper strategy weights "
        f"source={weights_info['source']} micro={pw['micro']:.3f} nn={pw['nn']:.3f} lasso={pw['lasso']:.3f}",
        flush=True,
    )
    journal.log_event(
        {
            "type": "paper_weights",
            "source": weights_info["source"],
            "weights": pw,
            "meta": weights_info.get("meta", {}),
        }
    )

    decision_engine = DecisionEngine(
        threshold_arms=list(cfg.strategy.threshold_arms),
        c_u=cfg.labels.c_u,
        c_d=cfg.labels.c_d,
        clip_min_pct=cfg.labels.clip_min_pct,
        clip_max_pct=cfg.labels.clip_max_pct,
        w_flow=cfg.strategy.w_flow,
        w_mp=cfg.strategy.w_mp,
        w_paper_micro=float(pw["micro"]),
        w_paper_nn=float(pw["nn"]),
        w_paper_lasso=float(pw["lasso"]),
        paper_consensus_min=cfg.strategy.paper_consensus_min,
    )
    paper_heads = PaperStrategyHeads(
        w_micro=float(pw["micro"]),
        w_nn=float(pw["nn"]),
        w_lasso=float(pw["lasso"]),
    )

    fill_model = FillModel(
        taker_fee=cfg.execution.taker_fee,
        slip_min_frac=cfg.execution.slip_min_frac,
        impact_coeff=cfg.execution.impact_coeff,
    )
    broker = PaperBroker(fill_model=fill_model, notional=cfg.notional, panel_leverage=cfg.panel_leverage)
    risk = RiskManager(
        daily_loss_u_limit=cfg.execution.daily_loss_u_limit,
        daily_kill_consecutive_fails=cfg.execution.daily_kill_consecutive_fails,
    )

    state_machine = SOPStateMachine(
        broker=broker,
        risk_manager=risk,
        stable_direction_seconds=cfg.strategy.stable_direction_seconds,
        judgment_seconds=cfg.strategy.judgment_seconds,
        judgment_progress_frac_of_d=cfg.strategy.judgment_progress_frac_of_d,
        p_exit=cfg.strategy.p_exit,
        cooldown_seconds=cfg.strategy.cooldown_seconds,
        trailing_frac=cfg.execution.trailing_frac,
    )

    model60: OnlineLogisticFTRL | None = None
    model300: OnlineLogisticFTRL | None = None

    calib60 = OnlineBinCalibrator(bins=cfg.model.calibration_bins)
    calib300 = OnlineBinCalibrator(bins=cfg.model.calibration_bins)
    ensemble = EnsembleWeighter(alpha=cfg.model.brier_alpha)

    drift60 = DriftDetector(
        fast_alpha=cfg.model.drift_fast_alpha,
        slow_alpha=cfg.model.drift_slow_alpha,
        trigger_ratio=cfg.model.drift_trigger_ratio,
    )
    drift300 = DriftDetector(
        fast_alpha=cfg.model.drift_fast_alpha,
        slow_alpha=cfg.model.drift_slow_alpha,
        trigger_ratio=cfg.model.drift_trigger_ratio,
    )
    cp60 = WeightCheckpoint()
    cp300 = WeightCheckpoint()

    trial_context: dict[str, dict] = {}
    decision_count = 0
    last_heartbeat_ms = 0
    warmup_min_updates = 8
    warmup_interval_ms = 30_000
    warmup_hold_ms = (cfg.strategy.stable_direction_seconds + 2) * 1000
    warmup_last_start_ms = 0
    warmup_until_ms = 0

    latest_mark = 0.0
    latency_ewma_ms = 0.0
    latency_initialized = False

    def decision_rationale(detail: dict) -> str:
        if not detail:
            return "n/a"
        direction_label = str(detail.get("direction_label", "n/a"))
        top_driver = str(detail.get("top_driver", "n/a"))
        try:
            direction_score = float(detail.get("direction_score", 0.0))
        except (TypeError, ValueError):
            direction_score = 0.0
        return f"{direction_label} driver={top_driver} score={direction_score:.4f}"

    def market_context() -> dict[str, float]:
        tob = orderbook.top_of_book()
        mid = orderbook.mid
        return {
            "bid": tob.bid,
            "ask": tob.ask,
            "mid": mid,
            "mark": latest_mark if latest_mark > 0 else mid,
            "spread_frac": orderbook.spread_frac,
            "depth_near": orderbook.depth_near_qty(),
        }

    def latency_ok() -> bool:
        if not latency_initialized:
            return False
        return latency_ewma_ms <= cfg.features.latency_warn_ms

    def log_status(msg: str) -> None:
        journal.log_event({"type": "market_status", "ts_ms": int(time.time() * 1000), "transport": cfg.transport, "msg": msg})
        print(f"[{cfg.transport}] {msg}", flush=True)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None)) as rest_session:
        await orderbook.sync_with_snapshot(session=rest_session)

        def handle_closed_trade(ts_ms: int, closed: ClosedTrade) -> None:
            nonlocal model60, model300
            ctx = trial_context.get(closed.trade_id)
            entry_reason = str(ctx.get("entry_reason", "")) if ctx else ""
            entry_reason_detail = dict(ctx.get("entry_reason_detail", {})) if ctx else {}
            print(
                f"[exit] trade_id={closed.trade_id} reason={closed.reason} pnl={closed.realized_pnl:.4f} "
                f"mae={closed.mae:.4f} mfe={closed.mfe:.4f}",
                flush=True,
            )
            journal.log_trade({
                "type": "closed_trade",
                "ts_ms": ts_ms,
                "ts_us": int(time.time_ns() // 1000),
                **dataclasses.asdict(closed),
                "entry_reason": entry_reason,
                "entry_reason_detail": entry_reason_detail,
                "entry_rationale": decision_rationale(entry_reason_detail),
                "state": state_machine.state,
                "realized_total": broker.realized_pnl_total,
            })
            state_machine.on_trade_closed(ts_ms=ts_ms, closed_trade=closed)
            decision_engine.on_trade_closed(arm_idx=closed.arm_idx, pnl=closed.realized_pnl)

            if ctx is not None and model300 is not None:
                w300, _ = model300.get_weights()
                report = contribution_report(
                    weights=w300,
                    feature_names=vectorizer.names,
                    z_vec=ctx["x"],
                    top_n=8,
                )
                journal.log_reflection({
                    "type": "trade_reflection",
                    "ts_ms": ts_ms,
                    "trade_id": closed.trade_id,
                    "pnl": closed.realized_pnl,
                    "entry_reason": entry_reason,
                    "entry_reason_detail": entry_reason_detail,
                    "entry_rationale": decision_rationale(entry_reason_detail),
                    "top_positive": report["top_positive"],
                    "top_negative": report["top_negative"],
                })

        def process_labels(ts_ms: int, mark: float) -> None:
            nonlocal model60, model300
            if model60 is None or model300 is None:
                return

            results = labeler.update(ts_ms=ts_ms, mark_price=mark)
            for res in results:
                ctx = trial_context.get(res.trial_id)
                if ctx is None:
                    continue

                x = ctx["x"]
                if res.horizon_s <= 60:
                    upd = model60.update(x=x, y=res.y)
                    calib60.update(ctx["p60"], res.y)
                    ensemble.update(60, ctx["p60"], res.y)
                    brier = (ctx["p60"] - (1.0 if res.y > 0 else 0.0)) ** 2
                    drift = drift60.update(upd.loss)
                    cp60.maybe_update(score=drift.slow, state=model60.export_state())
                    if drift.drift and cp60.has_state():
                        model60.import_state(cp60.state)
                        journal.log_event({"type": "drift_reset", "model": "m60", "ts_ms": ts_ms, "fast": drift.fast, "slow": drift.slow})

                    journal.log_model_update({
                        "type": "model_update",
                        "model": "m60",
                        "ts_ms": ts_ms,
                        "trial_id": res.trial_id,
                        "horizon_s": res.horizon_s,
                        "y": res.y,
                        "p_before": ctx["p60"],
                        "loss": upd.loss,
                        "brier": brier,
                        "reason": res.reason,
                    })
                else:
                    upd = model300.update(x=x, y=res.y)
                    calib300.update(ctx["p300"], res.y)
                    ensemble.update(300, ctx["p300"], res.y)
                    brier = (ctx["p300"] - (1.0 if res.y > 0 else 0.0)) ** 2
                    drift = drift300.update(upd.loss)
                    cp300.maybe_update(score=drift.slow, state=model300.export_state())
                    if drift.drift and cp300.has_state():
                        model300.import_state(cp300.state)
                        journal.log_event({"type": "drift_reset", "model": "m300", "ts_ms": ts_ms, "fast": drift.fast, "slow": drift.slow})

                    journal.log_model_update({
                        "type": "model_update",
                        "model": "m300",
                        "ts_ms": ts_ms,
                        "trial_id": res.trial_id,
                        "horizon_s": res.horizon_s,
                        "y": res.y,
                        "p_before": ctx["p300"],
                        "loss": upd.loss,
                        "brier": brier,
                        "reason": res.reason,
                    })

                pending = ctx["pending"]
                pending.discard(res.horizon_s)
                if not pending:
                    trial_context.pop(res.trial_id, None)

        async def on_second_tick(sec_ts_ms: int) -> None:
            nonlocal model60, model300, decision_count, last_heartbeat_ms
            nonlocal warmup_last_start_ms, warmup_until_ms

            mctx = market_context()
            if mctx["mark"] > 0:
                for closed in broker.update_mark(ts_ms=sec_ts_ms, mark=mctx["mark"], market_ctx=mctx):
                    handle_closed_trade(ts_ms=sec_ts_ms, closed=closed)
                process_labels(ts_ms=sec_ts_ms, mark=mctx["mark"])

            bundle = feature_engine.finalize_second(
                sec_ts_ms=sec_ts_ms,
                book_stable=orderbook.book_stable,
                latency_ok=latency_ok(),
                spread_max_frac=cfg.strategy.spread_max_frac,
            )
            if bundle is None:
                return

            raw = bundle["raw"]
            z = bundle["z"]
            rv300 = float(bundle["rv_300"])

            paper_out = paper_heads.evaluate(raw)
            paper_features = paper_out.as_features()
            raw.update(paper_features)
            z.update(paper_features)

            vectorizer.fit_if_needed(z)
            x = vectorizer.to_array(z)

            if model60 is None or model300 is None:
                dim = len(vectorizer.names)
                model60 = OnlineLogisticFTRL(
                    dim=dim,
                    alpha=cfg.model.ftrl_alpha,
                    beta=cfg.model.ftrl_beta,
                    l1=cfg.model.ftrl_l1,
                    l2=cfg.model.ftrl_l2,
                    name="m60",
                )
                model300 = OnlineLogisticFTRL(
                    dim=dim,
                    alpha=cfg.model.ftrl_alpha,
                    beta=cfg.model.ftrl_beta,
                    l1=cfg.model.ftrl_l1,
                    l2=cfg.model.ftrl_l2,
                    name="m300",
                )

            p60_raw = model60.predict_proba(x)
            p300_raw = model300.predict_proba(x)

            p60 = calib60.calibrate(p60_raw)
            p300 = calib300.calibrate(p300_raw)
            alpha60 = ensemble.alpha_for_60()
            p_model = alpha60 * p60 + (1.0 - alpha60) * p300
            paper_blend = max(0.0, min(1.0, float(cfg.strategy.paper_blend)))
            p_final = (1.0 - paper_blend) * p_model + paper_blend * float(paper_out.ensemble_prob_long)

            decision = decision_engine.evaluate(
                ts_ms=sec_ts_ms,
                features=raw,
                p60=p60,
                p300=p300,
                p_final=p_final,
                rv300=rv300,
            )

            # Bootstrap: without labeled outcomes, online models stay at p=0.5 forever.
            # Periodic warmup windows allow the SOP trigger logic to generate first trials.
            updates_min = min(model60.updates, model300.updates)
            gates_pass = (
                float(raw.get("book_stable", 0.0)) >= 0.5
                and float(raw.get("latency_ok", 0.0)) >= 0.5
                and float(raw.get("spread_ok", 0.0)) >= 0.5
            )
            if updates_min < warmup_min_updates and gates_pass and not risk.daily_kill:
                if sec_ts_ms <= warmup_until_ms:
                    d = dict(decision.reason_detail)
                    d["override"] = "warmup_window"
                    decision = dataclasses.replace(decision, can_trade=True, reason="warmup_window", reason_detail=d)
                elif sec_ts_ms - warmup_last_start_ms >= warmup_interval_ms and broker.position is None:
                    warmup_last_start_ms = sec_ts_ms
                    warmup_until_ms = sec_ts_ms + warmup_hold_ms
                    d = dict(decision.reason_detail)
                    d["override"] = "warmup_start"
                    decision = dataclasses.replace(decision, can_trade=True, reason="warmup_start", reason_detail=d)
                    print(
                        f"[warmup] starting bootstrap window updates=({model60.updates},{model300.updates})",
                        flush=True,
                    )

            journal.log_decision({
                "type": "decision",
                "ts_ms": sec_ts_ms,
                "ts_us": int(time.time_ns() // 1000),
                "state": state_machine.state,
                "can_trade": decision.can_trade,
                "reason": decision.reason,
                "direction": decision.direction,
                "p60": decision.p60,
                "p300": decision.p300,
                "p_model": p_model,
                "p_paper": paper_out.ensemble_prob_long,
                "p_final": decision.p_final,
                "ev": decision.ev,
                "p_min": decision.p_min,
                "ev_min": decision.ev_min,
                "u": decision.u,
                "d": decision.d,
                "arm_idx": decision.arm_idx,
                "spread_frac": mctx["spread_frac"],
                "latency_ewma_ms": latency_ewma_ms,
                "reason_detail": decision.reason_detail,
                "direction_score": decision.reason_detail.get("direction_score", 0.0),
                "top_driver": decision.reason_detail.get("top_driver", ""),
                "direction_label": decision.reason_detail.get("direction_label", ""),
                "ofi_60": raw.get("ofi_60", 0.0),
                "ofi_300": raw.get("ofi_300", 0.0),
                "hawkes_imb_60": raw.get("hawkes_imb_60", 0.0),
                "micropressure_60": raw.get("micropressure_60", 0.0),
                "rv_300": raw.get("rv_300", 0.0),
                "paper_micro_signal": paper_out.micro_signal,
                "paper_nn_signal": paper_out.nn_signal,
                "paper_lasso_signal": paper_out.lasso_signal,
                "paper_ensemble_signal": paper_out.ensemble_signal,
                "paper_ensemble_score": paper_out.ensemble_score,
                "book_stable": raw.get("book_stable", 0.0),
                "latency_ok": raw.get("latency_ok", 0.0),
            })
            decision_count += 1

            if sec_ts_ms - last_heartbeat_ms >= 30_000:
                last_heartbeat_ms = sec_ts_ms
                print(
                    "[hb] "
                    f"ts={sec_ts_ms} state={state_machine.state} "
                    f"p={p_final:.3f} model={p_model:.3f} paper={paper_out.ensemble_prob_long:.3f} ev={decision.ev:.6f} "
                    f"spread={mctx['spread_frac']:.6f} "
                    f"trades={len(broker.closed_trades)} pnl={broker.realized_pnl_total:.4f} "
                    f"updates=({model60.updates},{model300.updates}) reason={decision.reason} "
                    f"rationale=({decision_rationale(decision.reason_detail)})",
                    flush=True,
                )

            entry_events = state_machine.step(
                ts_ms=sec_ts_ms,
                decision=decision,
                features=raw,
                market_ctx=mctx,
            )

            for ev in entry_events:
                p0 = mctx["mark"] if mctx["mark"] > 0 else mctx["mid"]
                print(
                    f"[entry] trade_id={ev.trade_id} dir={'LONG' if ev.direction > 0 else 'SHORT'} "
                    f"p={ev.p_final:.3f} u={ev.u:.4f} d={ev.d:.4f} arm={ev.arm_idx} "
                    f"rationale=({decision_rationale(decision.reason_detail)})",
                    flush=True,
                )
                journal.log_trade(
                    {
                        "type": "open_trade",
                        "ts_ms": ev.ts_ms,
                        "ts_us": int(time.time_ns() // 1000),
                        "trade_id": ev.trade_id,
                        "direction": ev.direction,
                        "p60": ev.p60,
                        "p300": ev.p300,
                        "p_final": ev.p_final,
                        "u": ev.u,
                        "d": ev.d,
                        "arm_idx": ev.arm_idx,
                        "entry_reason": decision.reason,
                        "entry_reason_detail": decision.reason_detail,
                        "entry_rationale": decision_rationale(decision.reason_detail),
                        "state": state_machine.state,
                        "mid": mctx["mid"],
                        "mark": mctx["mark"],
                    }
                )
                labeler.add_trial(
                    trial_id=ev.trade_id,
                    direction=ev.direction,
                    p0=p0,
                    u=ev.u,
                    d=ev.d,
                    ts_ms=ev.ts_ms,
                )
                trial_context[ev.trade_id] = {
                    "x": x.copy(),
                    "z": z.copy(),
                    "p60": ev.p60,
                    "p300": ev.p300,
                    "p_final": ev.p_final,
                    "pending": set(cfg.labels.horizons_s),
                    "entry_reason": decision.reason,
                    "entry_reason_detail": dict(decision.reason_detail),
                }

        async def on_event(stream: str, data: dict, recv_ts_ms: int) -> None:
            nonlocal latest_mark, latency_ewma_ms, latency_initialized

            evt_ts_ms = int(data.get("E", data.get("T", recv_ts_ms)))
            delay_ms = max(0, recv_ts_ms - evt_ts_ms)
            if not latency_initialized:
                latency_ewma_ms = float(delay_ms)
                latency_initialized = True
            else:
                latency_ewma_ms = 0.95 * latency_ewma_ms + 0.05 * float(delay_ms)

            if "@depth" in stream:
                metrics = orderbook.ingest_depth_event(event=data, recv_ts_ms=recv_ts_ms)
                if orderbook.needs_resync:
                    await orderbook.maybe_resync(session=rest_session)
                if metrics is not None:
                    md = dataclasses.asdict(metrics)
                    md["micropressure"] = ((metrics.micro - metrics.mid) / metrics.mid) if metrics.mid > 0 else 0.0
                    feature_engine.ingest_book(metrics=md, ts_ms=recv_ts_ms)

            elif "@aggTrade" in stream:
                sign = -1 if bool(data.get("m", False)) else 1
                qty = float(data.get("q", 0.0))
                price = float(data.get("p", 0.0))
                trade_ts_ms = int(data.get("T", recv_ts_ms))
                if qty > 0 and price > 0:
                    orderbook.record_trade(price=price, qty=qty)
                    feature_engine.ingest_trade(sign=sign, qty=qty, ts_ms=trade_ts_ms)

            elif "@markPrice" in stream:
                latest_mark = float(data.get("p", data.get("markPrice", 0.0)))
                if latest_mark > 0:
                    feature_engine.ingest_mark(mark=latest_mark, ts_ms=recv_ts_ms)
                    mctx = market_context()
                    for closed in broker.update_mark(ts_ms=recv_ts_ms, mark=latest_mark, market_ctx=mctx):
                        handle_closed_trade(ts_ms=recv_ts_ms, closed=closed)

            ticks = clock.advance(evt_ts_ms)
            for sec_ts_ms in ticks:
                await on_second_tick(sec_ts_ms=sec_ts_ms)

        async def on_status(msg: str) -> None:
            log_status(msg)

        async def _rest_json(url: str, params: dict[str, str]) -> object:
            async with rest_session.get(url, params=params) as resp:
                resp.raise_for_status()
                return await resp.json()

        async def run_rest_feed() -> None:
            nonlocal latest_mark, latency_ewma_ms, latency_initialized

            last_trade_id: int | None = None
            next_depth_poll_ms = 0
            next_trades_poll_ms = 0
            next_mark_poll_ms = 0
            cooldown_until_ms = 0
            backoff_ms = 1200

            depth_poll_ms = max(1200, int(cfg.ws.rest_depth_poll_ms))
            trades_poll_ms = max(250, int(cfg.ws.rest_trades_poll_ms))
            mark_poll_ms = max(1000, int(cfg.ws.rest_mark_poll_ms))

            log_status(
                "REST polling started "
                f"(depth={depth_poll_ms}ms trades={trades_poll_ms}ms mark={mark_poll_ms}ms)"
            )

            while not stop_event.is_set():
                now_us = int(time.time_ns() // 1000)
                now_ms = int(now_us // 1000)
                if now_ms < cooldown_until_ms:
                    await asyncio.sleep(0.05)
                    continue
                loop_had_io = False
                try:
                    if now_ms >= next_depth_poll_ms:
                        snapshot = await _rest_json(
                            cfg.ws.rest_depth_url,
                            {"symbol": cfg.symbol, "limit": "100"},
                        )
                        if isinstance(snapshot, dict) and snapshot.get("lastUpdateId") is not None:
                            orderbook.apply_snapshot(snapshot)
                            metrics = orderbook._compute_metrics(ts_ms=now_ms)
                            md = dataclasses.asdict(metrics)
                            md["micropressure"] = ((metrics.micro - metrics.mid) / metrics.mid) if metrics.mid > 0 else 0.0
                            feature_engine.ingest_book(metrics=md, ts_ms=now_ms)
                        next_depth_poll_ms = now_ms + depth_poll_ms
                        loop_had_io = True

                    if now_ms >= next_trades_poll_ms:
                        params = {"symbol": cfg.symbol, "limit": "300"}
                        if last_trade_id is not None:
                            params["fromId"] = str(last_trade_id + 1)
                        payload = await _rest_json(cfg.ws.rest_trades_url, params)
                        if isinstance(payload, list):
                            for row in payload:
                                if not isinstance(row, dict):
                                    continue
                                trade_id = int(row.get("a", row.get("id", 0)))
                                if last_trade_id is not None and trade_id <= last_trade_id:
                                    continue
                                price = float(row.get("p", 0.0))
                                qty = float(row.get("q", 0.0))
                                if price <= 0.0 or qty <= 0.0:
                                    continue
                                trade_ts_ms = int(row.get("T", row.get("time", now_ms)))
                                sign = -1 if bool(row.get("m", False)) else 1
                                orderbook.record_trade(price=price, qty=qty)
                                feature_engine.ingest_trade(sign=sign, qty=qty, ts_ms=trade_ts_ms)

                                delay_ms = max(0.0, float(now_ms - trade_ts_ms))
                                if not latency_initialized:
                                    latency_ewma_ms = delay_ms
                                    latency_initialized = True
                                else:
                                    latency_ewma_ms = 0.95 * latency_ewma_ms + 0.05 * delay_ms

                                for sec_ts_ms in clock.advance(trade_ts_ms):
                                    await on_second_tick(sec_ts_ms=sec_ts_ms)
                                last_trade_id = trade_id if last_trade_id is None else max(last_trade_id, trade_id)
                        next_trades_poll_ms = now_ms + trades_poll_ms
                        loop_had_io = True

                    if now_ms >= next_mark_poll_ms:
                        payload = await _rest_json(cfg.ws.rest_mark_url, {"symbol": cfg.symbol})
                        if isinstance(payload, dict):
                            latest_mark = float(payload.get("markPrice", payload.get("p", 0.0)))
                        else:
                            latest_mark = 0.0
                        if latest_mark > 0:
                            feature_engine.ingest_mark(mark=latest_mark, ts_ms=now_ms)
                            mctx = market_context()
                            for closed in broker.update_mark(ts_ms=now_ms, mark=latest_mark, market_ctx=mctx):
                                handle_closed_trade(ts_ms=now_ms, closed=closed)
                        next_mark_poll_ms = now_ms + mark_poll_ms
                        loop_had_io = True

                    for sec_ts_ms in clock.advance(now_ms):
                        await on_second_tick(sec_ts_ms=sec_ts_ms)
                    backoff_ms = max(1200, int(backoff_ms * 0.9))
                except aiohttp.ClientResponseError as exc:
                    if exc.status == 429:
                        cooldown_until_ms = now_ms + backoff_ms
                        next_depth_poll_ms = max(next_depth_poll_ms, cooldown_until_ms)
                        next_trades_poll_ms = max(next_trades_poll_ms, cooldown_until_ms)
                        next_mark_poll_ms = max(next_mark_poll_ms, cooldown_until_ms)
                        log_status(f"rate_limited_429 backing_off_ms={backoff_ms}")
                        backoff_ms = min(15_000, int(backoff_ms * 1.8))
                        await asyncio.sleep(cooldown_until_ms / 1000.0 - now_ms / 1000.0 + 0.01)
                        continue
                    log_status(f"rest_http_error status={exc.status} msg={exc.message}")
                    await asyncio.sleep(0.8)
                    continue
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    log_status(f"rest_error {type(exc).__name__}: {exc}")
                    await asyncio.sleep(0.8)
                    continue

                if loop_had_io:
                    await asyncio.sleep(0.001)
                else:
                    await asyncio.sleep(0.01)

        tasks: list[asyncio.Task] = []
        if cfg.transport == "ws":
            client = BinanceCombinedWSClient(
                url=ws_url,
                on_event=on_event,
                on_status=on_status,
                backoff=ExponentialBackoff(
                    min_seconds=cfg.ws.reconnect_min_s,
                    max_seconds=cfg.ws.reconnect_max_s,
                    factor=cfg.ws.reconnect_factor,
                ),
                receive_timeout_s=cfg.ws.receive_timeout_s,
            )
            tasks.append(asyncio.create_task(client.run(stop_event=stop_event), name="ws_run"))
        else:
            tasks.append(asyncio.create_task(run_rest_feed(), name="rest_run"))

        if cfg.runtime_seconds is not None and cfg.runtime_seconds > 0:
            async def _auto_stop() -> None:
                await asyncio.sleep(cfg.runtime_seconds)
                stop_event.set()

            tasks.append(asyncio.create_task(_auto_stop(), name="auto_stop"))

        await stop_event.wait()

        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    summary = {
        "symbol": cfg.symbol,
        "run_dir": str(cfg.paths.run_dir),
        "realized_pnl_total": broker.realized_pnl_total,
        "closed_trades": len(broker.closed_trades),
        "daily_kill": risk.daily_kill,
        "state": state_machine.state,
    }
    (cfg.paths.run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    journal.log_event({"type": "shutdown", **summary})
    print(f"[ms_sop21] stopped summary={json.dumps(summary)}", flush=True)
    journal.close()


def build_config(args: argparse.Namespace) -> AppConfig:
    cfg = AppConfig(
        symbol=args.symbol.upper(),
        paper=bool(args.paper),
        transport=str(args.transport).lower(),
        notional=float(args.notional),
        panel_leverage=float(args.panel_leverage),
        include_klines=bool(args.include_klines),
        runtime_seconds=args.runtime_seconds,
    )
    cfg.ws.rest_depth_poll_ms = int(args.rest_depth_poll_ms)
    cfg.ws.rest_trades_poll_ms = int(args.rest_trades_poll_ms)
    cfg.ws.rest_mark_poll_ms = int(args.rest_mark_poll_ms)
    cfg.strategy.auto_weight_from_backtest = not bool(args.no_auto_weights)
    cfg.strategy.backtest_summary_json = str(args.backtest_summary_json or "")
    return cfg


def main() -> None:
    args = parse_args()
    cfg = build_config(args)
    try:
        asyncio.run(run(cfg))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
