from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, List

import json
import sys

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from common.agg_trade_event_replay import SimplePortfolio, SimplePosition, load_trade_arrays_from_lake
from runners.run_exact_paper_native_backtests import (
    _conditional_probs,
    _fit_best_copula,
    _fit_distribution,
    _kss_tstat,
    _load_cached_bars,
    _ols_beta,
)


RESULTS_DIR = BACKTESTING_ROOT / "results"
LAKE_ROOT = BACKTESTING_ROOT.parent / "data" / "lake"


@dataclass
class FillRunRow:
    strategy: str
    total_return: float
    sharpe: float
    max_drawdown: float
    trade_count: int
    result_file: str
    plot_file: str


def _metrics_from_equity(equity: pd.Series) -> Dict[str, float]:
    rets = equity.pct_change().replace([np.inf, -np.inf], np.nan).fillna(0.0)
    dd = (equity / equity.cummax()) - 1.0
    daily = equity.resample("1D").last().dropna().pct_change().dropna()
    sharpe = 0.0
    if len(daily) > 1 and float(daily.std(ddof=0)) > 0.0:
        sharpe = float((daily.mean() / daily.std(ddof=0)) * np.sqrt(365.0))
    return {
        "total_return": float(equity.iloc[-1] / equity.iloc[0] - 1.0),
        "sharpe": sharpe,
        "max_drawdown": float(dd.min()) if len(dd) else 0.0,
    }


def _plot_equity(equity: pd.Series, title: str, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(15, 6))
    ax.plot(equity.index, equity.values, linewidth=1.15)
    ax.set_title(title)
    ax.set_xlabel("UTC Time")
    ax.set_ylabel("Equity")
    ax.grid(True, alpha=0.25)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _next_trade_fill(trade_data: Dict[str, np.ndarray], ts: int) -> tuple[int, float]:
    idx = int(np.searchsorted(trade_data["ts"], ts, side="left"))
    if idx >= len(trade_data["ts"]):
        return int(trade_data["ts"][-1]), float(trade_data["price"][-1])
    return int(trade_data["ts"][idx]), float(trade_data["price"][idx])


def _apply_multi_symbol_schedule(
    *,
    schedules: Dict[str, List[List[float]]],
    trade_data: Dict[str, Dict[str, np.ndarray]],
    mark_prices: pd.DataFrame,
    initial_cash: float = 100_000.0,
    fees_bps: float = 5.0,
    slippage_bps: float = 0.1,
) -> Dict[str, Any]:
    fee_rate = fees_bps / 10_000.0
    slip_rate = slippage_bps / 10_000.0
    positions: Dict[str, SimplePosition] = {sym: SimplePosition() for sym in schedules}
    cash = float(initial_cash)
    blotter: List[Dict[str, Any]] = []

    requests: List[Dict[str, Any]] = []
    for symbol, changes in schedules.items():
        for raw_ts, target_qty in changes:
            fill_ts, raw_px = _next_trade_fill(trade_data[symbol], int(raw_ts))
            requests.append({"ts": fill_ts, "symbol": symbol, "target_qty": float(target_qty), "raw_px": raw_px})
    requests.sort(key=lambda item: (int(item["ts"]), str(item["symbol"])))

    req_idx = 0
    last_price: Dict[str, float] = {sym: float(mark_prices[sym].iloc[0]) for sym in schedules}
    equity_rows: List[Dict[str, Any]] = []
    current_positions = {sym: SimplePosition() for sym in schedules}

    def apply_fill(symbol: str, target_qty: float, raw_px: float, ts: int) -> None:
        nonlocal cash
        pos = current_positions[symbol]
        delta_qty = float(target_qty - pos.qty)
        if abs(delta_qty) < 1e-12:
            return
        fill_px = raw_px * (1.0 + slip_rate) if delta_qty > 0.0 else raw_px * (1.0 - slip_rate)
        side = 1 if delta_qty > 0.0 else -1
        qty = abs(delta_qty)
        fee = qty * fill_px * fee_rate
        portfolio = SimplePortfolio(cash=cash, position=pos)
        update = portfolio.apply_fill(side, qty, fill_px, fee)
        cash = portfolio.cash
        current_positions[symbol] = portfolio.position
        last_price[symbol] = raw_px
        blotter.append(
            {
                "ts": int(ts),
                "symbol": symbol,
                "side": "BUY" if side > 0 else "SELL",
                "qty": float(qty),
                "price": float(fill_px),
                "fee": float(fee),
                "target_qty": float(target_qty),
                "realized_pnl": float(update["realized_pnl"]),
            }
        )

    for ts, row in mark_prices.iterrows():
        ts_ms = int(pd.Timestamp(ts).timestamp() * 1000)
        while req_idx < len(requests) and int(requests[req_idx]["ts"]) <= ts_ms:
            req = requests[req_idx]
            apply_fill(str(req["symbol"]), float(req["target_qty"]), float(req["raw_px"]), int(req["ts"]))
            req_idx += 1
        for symbol in last_price:
            if symbol in row and pd.notna(row[symbol]):
                last_price[symbol] = float(row[symbol])
        equity = cash + sum(float(current_positions[sym].qty) * float(last_price[sym]) for sym in current_positions)
        equity_rows.append({"ts": ts_ms, "equity": float(equity)})

    equity_series = pd.Series(
        [row["equity"] for row in equity_rows],
        index=pd.to_datetime([row["ts"] for row in equity_rows], unit="ms", utc=True),
    )
    return {"equity": equity_series, "blotter": blotter, "trade_count": len(blotter), **_metrics_from_equity(equity_series)}


def _build_copula_schedules(start_day: str, end_day: str, initial_cash: float) -> tuple[Dict[str, List[List[float]]], pd.DataFrame]:
    btc = _load_cached_bars("BTCUSDT", "5m", start_day, end_day)[["dt", "close"]].rename(columns={"close": "btc"})
    eth = _load_cached_bars("ETHUSDT", "5m", start_day, end_day)[["dt", "close"]].rename(columns={"close": "eth"})
    sol = _load_cached_bars("SOLUSDT", "5m", start_day, end_day)[["dt", "close"]].rename(columns={"close": "sol"})
    merged = btc.merge(eth, on="dt").merge(sol, on="dt").dropna().sort_values("dt").reset_index(drop=True)
    formation_bars = 3 * 7 * 24 * 12
    trading_bars = 7 * 24 * 12
    alpha1 = 0.15
    alpha2 = 0.10
    schedules = {"ETHUSDT": [], "SOLUSDT": []}

    start_idx = formation_bars
    while start_idx + trading_bars < len(merged):
        form = merged.iloc[start_idx - formation_bars : start_idx].copy()
        trade = merged.iloc[start_idx : start_idx + trading_bars].copy()
        beta_eth = _ols_beta(form["btc"], form["eth"])
        beta_sol = _ols_beta(form["btc"], form["sol"])
        spread_eth = form["btc"] - (beta_eth * form["eth"])
        spread_sol = form["btc"] - (beta_sol * form["sol"])
        if not (
            pd.Series(spread_eth).pipe(lambda s: __import__("statsmodels").tsa.stattools.adfuller(s, maxlag=1, regression="c", autolag="AIC")[1]) < 0.10
            and pd.Series(spread_sol).pipe(lambda s: __import__("statsmodels").tsa.stattools.adfuller(s, maxlag=1, regression="c", autolag="AIC")[1]) < 0.10
            and _kss_tstat(pd.Series(spread_eth)) < -1.92
            and _kss_tstat(pd.Series(spread_sol)) < -1.92
        ):
            start_idx += trading_bars
            continue
        dist_eth = _fit_distribution(spread_eth.to_numpy(dtype=float))
        dist_sol = _fit_distribution(spread_sol.to_numpy(dtype=float))
        u_form = np.column_stack(
            [
                np.clip(dist_eth["dist"].cdf(spread_eth.to_numpy(dtype=float), *dist_eth["params"]), 1e-6, 1 - 1e-6),
                np.clip(dist_sol["dist"].cdf(spread_sol.to_numpy(dtype=float), *dist_sol["params"]), 1e-6, 1 - 1e-6),
            ]
        )
        copula_fit = _fit_best_copula(u_form)
        trade_spread_eth = trade["btc"] - (beta_eth * trade["eth"])
        trade_spread_sol = trade["btc"] - (beta_sol * trade["sol"])
        u1 = np.clip(dist_eth["dist"].cdf(trade_spread_eth.to_numpy(dtype=float), *dist_eth["params"]), 1e-6, 1 - 1e-6)
        u2 = np.clip(dist_sol["dist"].cdf(trade_spread_sol.to_numpy(dtype=float), *dist_sol["params"]), 1e-6, 1 - 1e-6)
        h1, h2 = _conditional_probs(copula_fit["name"], copula_fit["obj"], u1, u2)
        w_eth = abs(beta_eth) / max(abs(beta_eth) + abs(beta_sol), 1e-12)
        w_sol = abs(beta_sol) / max(abs(beta_eth) + abs(beta_sol), 1e-12)
        state = 0
        for i in range(len(trade)):
            ts_ms = int(pd.Timestamp(trade["dt"].iloc[i]).timestamp() * 1000)
            if state == 0:
                if h1[i] <= alpha1 and h2[i] >= 1.0 - alpha1:
                    schedules["ETHUSDT"].append([ts_ms, float(-(w_eth * initial_cash) / trade["eth"].iloc[i])])
                    schedules["SOLUSDT"].append([ts_ms, float((w_sol * initial_cash) / trade["sol"].iloc[i])])
                    state = 1
                elif h1[i] >= 1.0 - alpha1 and h2[i] <= alpha1:
                    schedules["ETHUSDT"].append([ts_ms, float((w_eth * initial_cash) / trade["eth"].iloc[i])])
                    schedules["SOLUSDT"].append([ts_ms, float(-(w_sol * initial_cash) / trade["sol"].iloc[i])])
                    state = -1
            elif state == 1 and h1[i] >= alpha2 and h2[i] <= 1.0 - alpha2:
                schedules["ETHUSDT"].append([ts_ms, 0.0])
                schedules["SOLUSDT"].append([ts_ms, 0.0])
                state = 0
            elif state == -1 and h1[i] <= 1.0 - alpha2 and h2[i] >= alpha2:
                schedules["ETHUSDT"].append([ts_ms, 0.0])
                schedules["SOLUSDT"].append([ts_ms, 0.0])
                state = 0
        if state != 0:
            ts_ms = int(pd.Timestamp(trade["dt"].iloc[-1]).timestamp() * 1000)
            schedules["ETHUSDT"].append([ts_ms, 0.0])
            schedules["SOLUSDT"].append([ts_ms, 0.0])
        start_idx += trading_bars

    mark_prices = merged.set_index("dt")[["eth", "sol"]].rename(columns={"eth": "ETHUSDT", "sol": "SOLUSDT"})
    return schedules, mark_prices


def _build_momentum_schedules(start_day: str, end_day: str, initial_cash: float) -> tuple[Dict[str, List[List[float]]], pd.DataFrame]:
    def daily(symbol: str) -> pd.Series:
        return _load_cached_bars(symbol, "1m", start_day, end_day).set_index("dt")["close"].resample("1D").last().dropna().rename(symbol)

    prices = pd.concat([daily("BTCUSDT"), daily("ETHUSDT"), daily("SOLUSDT")], axis=1).dropna()
    schedules = {"BTCUSDT": [], "ETHUSDT": [], "SOLUSDT": []}
    raw_weekly_returns: List[float] = []
    weekly_starts = prices.index[31::7]
    for rebalance_day in weekly_starts:
        formation_end = rebalance_day - pd.Timedelta(days=2)
        formation_start = formation_end - pd.Timedelta(days=30)
        hold_end = rebalance_day + pd.Timedelta(days=6)
        if formation_start not in prices.index or formation_end not in prices.index or hold_end not in prices.index:
            continue
        formation_ret = (prices.loc[formation_end] / prices.loc[formation_start]) - 1.0
        ranked = formation_ret.sort_values()
        loser = ranked.index[0]
        winner = ranked.index[-1]
        weekly_ret = 0.5 * ((prices.loc[hold_end, winner] / prices.loc[rebalance_day, winner]) - 1.0) - 0.5 * (
            (prices.loc[hold_end, loser] / prices.loc[rebalance_day, loser]) - 1.0
        )
        raw_weekly_returns.append(float(weekly_ret))
        hist = np.asarray(raw_weekly_returns[-8:], dtype=float)
        if len(hist) < 8:
            scale = 1.0
        else:
            sigma_pct = float(np.sqrt(np.mean((hist * 100.0) ** 2)))
            scale = 10.0 / sigma_pct if sigma_pct > 1e-12 else 1.0
        ts_ms = int(pd.Timestamp(rebalance_day).timestamp() * 1000)
        for sym in schedules:
            schedules[sym].append([ts_ms, 0.0])
        schedules[winner][-1][1] = float((0.5 * scale * initial_cash) / prices.loc[rebalance_day, winner])
        schedules[loser][-1][1] = float((-0.5 * scale * initial_cash) / prices.loc[rebalance_day, loser])
        exit_ts = int(pd.Timestamp(hold_end).timestamp() * 1000)
        schedules[winner].append([exit_ts, 0.0])
        schedules[loser].append([exit_ts, 0.0])
    return schedules, prices


def _run_strategy(name: str, schedules: Dict[str, List[List[float]]], mark_prices: pd.DataFrame, out_dir: Path) -> FillRunRow:
    trade_data = {symbol: load_trade_arrays_from_lake(LAKE_ROOT, symbol, mark_prices.index[0].date().isoformat(), mark_prices.index[-1].date().isoformat()) for symbol in schedules}
    result = _apply_multi_symbol_schedule(schedules=schedules, trade_data=trade_data, mark_prices=mark_prices)
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "result.json"
    plot_path = out_dir / "equity.png"
    result_path.write_text(json.dumps({"blotter": result["blotter"], "metrics": {k: result[k] for k in ["total_return", "sharpe", "max_drawdown", "trade_count"]}}, indent=2), encoding="utf-8")
    _plot_equity(result["equity"], f"{name} event-fill equity", plot_path)
    return FillRunRow(
        strategy=name,
        total_return=float(result["total_return"]),
        sharpe=float(result["sharpe"]),
        max_drawdown=float(result["max_drawdown"]),
        trade_count=int(result["trade_count"]),
        result_file=str(result_path),
        plot_file=str(plot_path),
    )


def main() -> None:
    start_day = "2025-11-01"
    end_day = "2026-03-05"
    initial_cash = 100_000.0
    run_dir = RESULTS_DIR / f"paper_event_fill_reduced_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S')}"
    run_dir.mkdir(parents=True, exist_ok=True)

    copula_sched, copula_marks = _build_copula_schedules(start_day, end_day, initial_cash)
    momentum_sched, momentum_marks = _build_momentum_schedules(start_day, end_day, initial_cash)

    rows = [
        _run_strategy("copula_pairs_reduced_event_fill", copula_sched, copula_marks, run_dir / "copula"),
        _run_strategy("vol_momentum_reduced_event_fill", momentum_sched, momentum_marks, run_dir / "momentum"),
    ]
    summary = {"generated_at_utc": datetime.now(UTC).isoformat(), "rows": [row.__dict__ for row in rows]}
    summary_path = run_dir / "summary.json"
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
