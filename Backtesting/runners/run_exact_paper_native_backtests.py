from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

import argparse
import json
import math

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.distributions.copula.api import ClaytonCopula, FrankCopula, GaussianCopula, GumbelCopula
from statsmodels.tsa.stattools import adfuller


THIS_DIR = Path(__file__).resolve().parent
BACKTESTING_ROOT = THIS_DIR.parent
RESULTS_DIR = BACKTESTING_ROOT / "results"
DATA_ROOT = BACKTESTING_ROOT.parent / "data" / "cache" / "bars"


@dataclass
class StrategyRun:
    strategy: str
    paper: str
    mode: str
    universe: List[str]
    timeframe: str
    total_return: float
    sharpe: float
    max_drawdown: float
    trade_count: int
    start: str
    end: str
    result_file: str
    plot_file: str
    notes: List[str]


def _json_default(value: Any) -> Any:
    if isinstance(value, (np.floating, np.integer)):
        return value.item()
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_default(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_json_default(v) for v in value]
    return value


def _load_cached_bars(symbol: str, tf: str, start_day: str, end_day: str) -> pd.DataFrame:
    base = DATA_ROOT / f"symbol={symbol}" / f"tf={tf}"
    if not base.exists():
        raise FileNotFoundError(f"Missing cached bars path: {base}")

    start_date = pd.Timestamp(start_day).date()
    end_date = pd.Timestamp(end_day).date()
    frames: List[pd.DataFrame] = []
    for year_dir in sorted(base.glob("year=*")):
        for part in sorted(year_dir.glob("part-*.parquet")):
            day = pd.Timestamp(part.stem.replace("part-", "")).date()
            if day < start_date or day > end_date:
                continue
            frames.append(pd.read_parquet(part))
    if not frames:
        raise FileNotFoundError(f"No cached bars for {symbol} {tf} between {start_day} and {end_day}")

    df = pd.concat(frames, ignore_index=True)
    if "ts" not in df.columns and "bar_ts" in df.columns:
        df = df.rename(columns={"bar_ts": "ts"})
    df = df.sort_values("ts").reset_index(drop=True)
    df["dt"] = pd.to_datetime(df["ts"], unit="ms", utc=True)
    for col in ["open", "high", "low", "close", "volume"]:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df


def _equity_metrics(equity: pd.Series, periods_per_year: float) -> Dict[str, float]:
    equity = equity.astype(float)
    if periods_per_year > 365.0 and isinstance(equity.index, pd.DatetimeIndex):
        # Risk is measured on days; on bars, a position marked once in a while looks riskless.
        rets = equity.resample("1D").last().dropna().pct_change().dropna()
        periods_per_year = 365.0
    else:
        rets = equity.pct_change().replace([np.inf, -np.inf], np.nan).fillna(0.0)
    total_return = float(equity.iloc[-1] / equity.iloc[0] - 1.0) if len(equity) else 0.0
    run_max = equity.cummax()
    dd = (equity / run_max) - 1.0
    max_dd = float(dd.min()) if len(dd) else 0.0
    vol = float(rets.std(ddof=0))
    mean = float(rets.mean())
    sharpe = 0.0
    if vol > 0.0:
        sharpe = float((mean / vol) * math.sqrt(periods_per_year))
    return {
        "total_return": total_return,
        "sharpe": sharpe,
        "max_drawdown": max_dd,
    }


def _plot_equity(series_map: Dict[str, pd.Series], title: str, out_path: Path) -> None:
    fig, ax = plt.subplots(figsize=(16, 7))
    for label, series in series_map.items():
        ax.plot(series.index, series.values, linewidth=1.1, label=label)
    ax.set_title(title)
    ax.set_xlabel("UTC Time")
    ax.set_ylabel("Equity")
    ax.grid(True, alpha=0.22)
    ax.legend(loc="best", fontsize=8)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
    fig.autofmt_xdate()
    fig.tight_layout()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=150)
    plt.close(fig)


def _calculate_grid_levels(start_price: float, grid_size: float, grid_numbers_half: int) -> List[float]:
    delta = start_price * grid_size
    levels = [start_price - delta * i for i in range(grid_numbers_half, 0, -1)]
    levels.append(start_price)
    levels += [start_price + delta * i for i in range(1, grid_numbers_half + 1)]
    return levels


def _calculate_profit_up(grid_numbers: int, grid_numbers_half: int, grid_size: float, grid_principal: float, fee_pct: float) -> float:
    return (grid_numbers_half * (grid_numbers_half + 1) / 2.0) * (grid_principal / grid_numbers) * (grid_size - fee_pct * 2.0)


def _calculate_profit_arb(grid_numbers: int, grid_numbers_half: int, grid_size: float, trade_count: int, grid_principal: float, fee_pct: float) -> float:
    return ((trade_count - grid_numbers_half) / 2.0) * (grid_principal / grid_numbers) * (grid_size - fee_pct * 2.0)


def _fund_next_grid(usdt: float, money_input: float, grid_principal: float) -> Tuple[float, float]:
    if usdt >= grid_principal:
        usdt -= grid_principal
    else:
        need = grid_principal - usdt
        money_input += need
        usdt = 0.0
    return usdt, money_input


def _reset_grid(initial_price: float, grid_size: float, grid_numbers_half: int) -> Tuple[List[float], float, float, int]:
    grid_levels = _calculate_grid_levels(initial_price, grid_size, grid_numbers_half)
    return grid_levels, grid_levels[0], grid_levels[-1], grid_levels.index(initial_price)


def _settle_last_grid_segment(
    close_price: float,
    grid_levels: List[float],
    trade_count: int,
    grid_numbers_half: int,
    grid_numbers: int,
    grid_principal: float,
    grid_size: float,
    fee_pct: float,
    usdt: float,
    coin: float,
) -> Tuple[float, float]:
    mid_idx = grid_numbers_half
    mid_price = grid_levels[mid_idx]
    per_grid_cash = grid_principal / grid_numbers
    mid_coin = (grid_principal / 2.0) / mid_price * (1.0 - fee_pct)
    idx = int(np.searchsorted(grid_levels, close_price, side="right") - 1)
    idx = int(np.clip(idx, 0, grid_numbers))
    if close_price >= mid_price:
        remain_count = grid_numbers - idx
        usdt += remain_count * per_grid_cash
        up_count = max(0, idx - mid_idx)
        usdt += up_count * per_grid_cash
        usdt += _calculate_profit_up(grid_numbers, up_count, grid_size, grid_principal, fee_pct)
        usdt += _calculate_profit_arb(grid_numbers, up_count, grid_size, trade_count, grid_principal, fee_pct)
        if grid_numbers_half > 0:
            coin += mid_coin * (remain_count / grid_numbers_half)
    else:
        down_count = max(0, mid_idx - idx)
        for j in range(mid_idx - 1, idx, -1):
            coin += (per_grid_cash / grid_levels[j]) * (1.0 - fee_pct * 2.0)
        usdt += _calculate_profit_arb(grid_numbers, down_count, grid_size, trade_count, grid_principal, fee_pct)
        unused_grids = grid_numbers_half - down_count
        usdt += unused_grids * per_grid_cash
        coin += mid_coin
    return usdt, coin


def run_dynamic_grid(
    btc_1m: pd.DataFrame,
    grid_sizes: Iterable[float],
    grid_half_list: Iterable[int],
    grid_principal: float = 100.0,
    fee_pct: float = 0.0008,
) -> Dict[str, Any]:
    results: List[Dict[str, Any]] = []
    opens = btc_1m["open"].to_numpy(dtype=float)
    lows = btc_1m["low"].to_numpy(dtype=float)
    highs = btc_1m["high"].to_numpy(dtype=float)
    closes = btc_1m["close"].to_numpy(dtype=float)
    times = btc_1m["dt"].tolist()

    for grid_size in grid_sizes:
        for grid_numbers_half in grid_half_list:
            usdt = 0.0
            coin = 0.0
            trade_count = 0
            money_input = grid_principal
            grid_count = 1
            grid_numbers = 2 * grid_numbers_half
            initial_price = float(opens[0])
            grid_levels, lower_bound, upper_bound, current_level = _reset_grid(initial_price, grid_size, grid_numbers_half)

            equity_curve: List[Tuple[pd.Timestamp, float]] = []
            total_crossings = 0
            prev_close = initial_price

            for i in range(len(btc_1m)):
                # Only the shorter way through the bar is certain. Always going to the low first
                # crossed grid lines twice in falling bars that may have been crossed once.
                low_first = closes[i] >= opens[i]
                turns = (lows[i], highs[i]) if low_first else (highs[i], lows[i])
                prices = [float(opens[i]), float(turns[0]), float(turns[1]), float(closes[i])]
                if i != 0:
                    prices[0] = prev_close

                for j in range(len(prices) - 1):
                    start_price = prices[j]
                    end_price = prices[j + 1]
                    if start_price < end_price:
                        while current_level < grid_numbers and start_price <= grid_levels[current_level + 1] < end_price:
                            current_level += 1
                            trade_count += 1
                            total_crossings += 1
                    else:
                        while current_level > 0 and end_price <= grid_levels[current_level - 1] < start_price:
                            current_level -= 1
                            trade_count += 1
                            total_crossings += 1

                    if end_price > upper_bound or current_level == grid_numbers:
                        usdt += _calculate_profit_up(grid_numbers, grid_numbers_half, grid_size, grid_principal, fee_pct)
                        usdt += _calculate_profit_arb(grid_numbers, grid_numbers_half, grid_size, trade_count, grid_principal, fee_pct)
                        usdt += grid_principal
                        grid_count += 1
                        trade_count = 0
                        usdt, money_input = _fund_next_grid(usdt, money_input, grid_principal)
                        initial_price = end_price
                        grid_levels, lower_bound, upper_bound, current_level = _reset_grid(initial_price, grid_size, grid_numbers_half)

                    if end_price < lower_bound or current_level == 0:
                        usdt += _calculate_profit_arb(grid_numbers, grid_numbers_half, grid_size, trade_count, grid_principal, fee_pct)
                        coin += (grid_principal / 2.0) / initial_price * (1.0 - fee_pct * 2.0)
                        for level in grid_levels[:grid_numbers_half]:
                            coin += (grid_principal / grid_numbers) / level * (1.0 - fee_pct * 2.0)
                        grid_count += 1
                        trade_count = 0
                        usdt, money_input = _fund_next_grid(usdt, money_input, grid_principal)
                        initial_price = end_price
                        grid_levels, lower_bound, upper_bound, current_level = _reset_grid(initial_price, grid_size, grid_numbers_half)

                prev_close = float(closes[i])
                # Money paid in for a new grid is no profit.
                worth = grid_principal + usdt + coin * closes[i] - (money_input - grid_principal)
                equity_curve.append((times[i], float(worth)))

            close_price = float(closes[-1])
            usdt, coin = _settle_last_grid_segment(
                close_price=close_price,
                grid_levels=grid_levels,
                trade_count=trade_count,
                grid_numbers_half=grid_numbers_half,
                grid_numbers=grid_numbers,
                grid_principal=grid_principal,
                grid_size=grid_size,
                fee_pct=fee_pct,
                usdt=usdt,
                coin=coin,
            )
            final_value = usdt + coin * close_price
            eq = pd.Series([v for _, v in equity_curve], index=pd.DatetimeIndex([t for t, _ in equity_curve], tz="UTC"))
            eq.iloc[-1] = final_value - (money_input - grid_principal)
            # Measured against all the money it asked for in the end, not against the first grid.
            eq += money_input - grid_principal
            stats_map = _equity_metrics(eq, periods_per_year=365.0 * 24.0 * 60.0)
            elapsed_days = max((eq.index[-1] - eq.index[0]).total_seconds() / 86400.0, 1.0)
            irr = (float(final_value / money_input) ** (365.0 / elapsed_days)) - 1.0 if money_input > 0 else 0.0
            results.append(
                {
                    "grid_size": float(grid_size),
                    "grid_numbers_half": int(grid_numbers_half),
                    "grid_count": int(grid_count),
                    "trade_count": int(total_crossings),
                    "money_input": float(money_input),
                    "final_value": float(final_value),
                    "irr": float(irr),
                    "equity": eq,
                    "total_return": float(final_value / money_input - 1.0) if money_input > 0 else 0.0,
                    "sharpe": stats_map["sharpe"],
                    "max_drawdown": stats_map["max_drawdown"],
                }
            )

    # Every grid gets the same share. The best one of the period is only known afterwards; until
    # December 2026 this runner reported that one.
    equity = sum(item["equity"] for item in results) / len(results)
    stats_map = _equity_metrics(equity, periods_per_year=365.0 * 24.0 * 60.0)
    paid_in = sum(item["money_input"] for item in results)
    return {
        "strategy": "dynamic_grid_2506_11921_native",
        "paper": "Dynamic Grid Trading Strategy: From Zero Expectation to Market Outperformance (arXiv:2506.11921, 2025)",
        "mode": "native_bar_method_portability",
        "timeframe": "1m",
        "universe": ["BTCUSDT"],
        "sweep": [{k: v for k, v in item.items() if k != "equity"} for item in results],
        "equity": equity,
        "total_return": sum(item["final_value"] for item in results) / paid_in - 1.0,
        "sharpe": stats_map["sharpe"],
        "max_drawdown": stats_map["max_drawdown"],
        "trade_count": sum(item["trade_count"] for item in results),
        "notes": [
            f"Equal shares in all {len(results)} grids; the sweep lists each of them.",
            "Logic ported from the paper's public GitHub implementation.",
            "Inside a minute the price is assumed to take the shorter way: first to the extreme behind it.",
            "Local run uses current BTCUSDT cached bars; symbol source should be treated as portability, not source-sample reproduction.",
        ],
    }


def _ols_beta(y: pd.Series, x: pd.Series) -> float:
    denom = float((x * x).sum())
    if abs(denom) < 1e-12:
        return 0.0
    return float((x * y).sum() / denom)


def _kss_tstat(series: pd.Series) -> float:
    x = pd.Series(series, dtype=float).dropna()
    if len(x) < 20:
        return float("inf")
    x = x - x.mean()
    dx = x.diff().dropna()
    x_lag = x.shift(1).dropna().loc[dx.index]
    reg_x = x_lag.pow(3)
    denom = float((reg_x * reg_x).sum())
    if denom <= 1e-12:
        return float("inf")
    beta = float((reg_x * dx).sum() / denom)
    resid = dx - beta * reg_x
    n = len(dx)
    se = math.sqrt(float((resid * resid).sum()) / max(n - 1, 1) / denom)
    if se <= 1e-12:
        return float("inf")
    return beta / se


def _fit_distribution(values: np.ndarray) -> Dict[str, Any]:
    values = np.asarray(values, dtype=float)
    candidates: List[Tuple[str, Any, Tuple[float, ...], int]] = [
        ("gaussian", stats.norm, stats.norm.fit(values), 2),
        ("student_t", stats.t, stats.t.fit(values), 3),
        ("cauchy", stats.cauchy, stats.cauchy.fit(values), 2),
    ]
    best = None
    for name, dist, params, k in candidates:
        loglik = float(np.sum(dist.logpdf(values, *params)))
        aic = (2.0 * k) - (2.0 * loglik)
        row = {"name": name, "dist": dist, "params": params, "aic": aic}
        if best is None or row["aic"] < best["aic"]:
            best = row
    assert best is not None
    return best


def _fit_best_copula(u: np.ndarray) -> Dict[str, Any]:
    tau = float(pd.DataFrame(u, columns=["u1", "u2"]).corr(method="kendall").iloc[0, 1])
    candidates: List[Dict[str, Any]] = []

    def _append(name: str, obj: Any, k: int = 1) -> None:
        loglik = float(np.sum(obj.logpdf(u)))
        aic = (2.0 * k) - (2.0 * loglik)
        candidates.append({"name": name, "obj": obj, "aic": aic})

    rho = float(GaussianCopula().fit_corr_param(u))
    rho = float(np.clip(rho, -0.99, 0.99))
    _append("gaussian", GaussianCopula(corr=rho))

    theta_f = float(FrankCopula().theta_from_tau(tau)) if abs(tau) > 1e-6 else 0.0
    if abs(theta_f) > 1e-6:
        _append("frank", FrankCopula(theta=theta_f))

    if tau > 1e-6:
        theta_c = float(ClaytonCopula().theta_from_tau(tau))
        if theta_c > 0:
            _append("clayton", ClaytonCopula(theta=theta_c))
        theta_g = float(GumbelCopula().theta_from_tau(tau))
        if theta_g >= 1.0:
            _append("gumbel", GumbelCopula(theta=theta_g))

    if not candidates:
        candidates.append({"name": "gaussian", "obj": GaussianCopula(corr=0.0), "aic": 0.0})

    return min(candidates, key=lambda item: item["aic"])


def _conditional_probs(copula_name: str, copula_obj: Any, u1: np.ndarray, u2: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    eps = 1e-6
    u1 = np.clip(np.asarray(u1, dtype=float), eps, 1.0 - eps)
    u2 = np.clip(np.asarray(u2, dtype=float), eps, 1.0 - eps)

    if copula_name == "gaussian":
        corr = np.asarray(copula_obj.corr, dtype=float)
        rho = float(corr if corr.ndim == 0 else corr[0, 1])
        z1 = stats.norm.ppf(u1)
        z2 = stats.norm.ppf(u2)
        denom = math.sqrt(max(1.0 - rho * rho, 1e-12))
        h2 = stats.norm.cdf((z2 - rho * z1) / denom)
        h1 = stats.norm.cdf((z1 - rho * z2) / denom)
        return h1, h2

    if copula_name == "frank":
        uv = np.column_stack([u1, u2])
        h2 = np.asarray(copula_obj.cdfcond_2g1(uv), dtype=float)
        h1 = np.asarray(copula_obj.cdfcond_2g1(np.column_stack([u2, u1])), dtype=float)
        return h1, h2

    if copula_name == "clayton":
        theta = float(copula_obj.theta)
        common = np.maximum(u1 ** (-theta) + u2 ** (-theta) - 1.0, eps)
        h2 = (common ** (-1.0 / theta - 1.0)) * (u1 ** (-theta - 1.0))
        h1 = (common ** (-1.0 / theta - 1.0)) * (u2 ** (-theta - 1.0))
        return np.clip(h1, eps, 1.0 - eps), np.clip(h2, eps, 1.0 - eps)

    if copula_name == "gumbel":
        theta = float(copula_obj.theta)
        a = np.maximum((-np.log(u1)) ** theta + (-np.log(u2)) ** theta, eps)
        c = np.exp(-(a ** (1.0 / theta)))
        h2 = c * (a ** (1.0 / theta - 1.0)) * ((-np.log(u1)) ** (theta - 1.0)) / u1
        h1 = c * (a ** (1.0 / theta - 1.0)) * ((-np.log(u2)) ** (theta - 1.0)) / u2
        return np.clip(h1, eps, 1.0 - eps), np.clip(h2, eps, 1.0 - eps)

    raise ValueError(f"Unsupported copula for conditional probabilities: {copula_name}")


def copula_states(h1: np.ndarray, h2: np.ndarray, *, alpha1: float, alpha2: float) -> np.ndarray:
    """What to hold after each bar: 1 long SOL short ETH, -1 the opposite, 0 nothing."""
    out = np.zeros(len(h1), dtype=int)
    state = 0
    for i in range(len(h1)):
        if state == 0:
            if h1[i] <= alpha1 and h2[i] >= 1.0 - alpha1:
                state = 1
            elif h1[i] >= 1.0 - alpha1 and h2[i] <= alpha1:
                state = -1
        elif state == 1 and h1[i] >= alpha2 and h2[i] <= 1.0 - alpha2:
            state = 0
        elif state == -1 and h1[i] <= 1.0 - alpha2 and h2[i] >= alpha2:
            state = 0
        out[i] = state
    return out


def run_copula_pairs_reduced(btc_5m: pd.DataFrame, eth_5m: pd.DataFrame, sol_5m: pd.DataFrame) -> Dict[str, Any]:
    merged = (
        btc_5m[["dt", "close"]]
        .rename(columns={"close": "btc"})
        .merge(eth_5m[["dt", "close"]].rename(columns={"close": "eth"}), on="dt", how="inner")
        .merge(sol_5m[["dt", "close"]].rename(columns={"close": "sol"}), on="dt", how="inner")
        .dropna()
        .sort_values("dt")
        .reset_index(drop=True)
    )
    formation_bars = 3 * 7 * 24 * 12
    trading_bars = 7 * 24 * 12
    alpha1 = 0.15
    alpha2 = 0.10
    fee_bps = 5.0
    fee_rate = fee_bps / 10_000.0

    returns = pd.DataFrame(
        {
            "dt": merged["dt"],
            "eth_ret": merged["eth"].pct_change().fillna(0.0),
            "sol_ret": merged["sol"].pct_change().fillna(0.0),
        }
    ).set_index("dt")

    portfolio_rets = pd.Series(0.0, index=pd.DatetimeIndex(merged["dt"], tz="UTC"))
    trades: List[Dict[str, Any]] = []
    diagnostics: List[Dict[str, Any]] = []

    start_idx = formation_bars
    while start_idx + trading_bars < len(merged):
        form = merged.iloc[start_idx - formation_bars : start_idx].copy()
        trade = merged.iloc[start_idx : start_idx + trading_bars].copy()

        beta_eth = _ols_beta(form["btc"], form["eth"])
        beta_sol = _ols_beta(form["btc"], form["sol"])
        spread_eth = form["btc"] - (beta_eth * form["eth"])
        spread_sol = form["btc"] - (beta_sol * form["sol"])

        adf_eth = adfuller(spread_eth, maxlag=1, regression="c", autolag="AIC")[1]
        adf_sol = adfuller(spread_sol, maxlag=1, regression="c", autolag="AIC")[1]
        kss_eth = _kss_tstat(spread_eth)
        kss_sol = _kss_tstat(spread_sol)
        diagnostics.append(
            {
                "formation_start": str(form["dt"].iloc[0]),
                "formation_end": str(form["dt"].iloc[-1]),
                "beta_eth": beta_eth,
                "beta_sol": beta_sol,
                "adf_p_eth": adf_eth,
                "adf_p_sol": adf_sol,
                "kss_t_eth": kss_eth,
                "kss_t_sol": kss_sol,
            }
        )

        if not (adf_eth < 0.10 and adf_sol < 0.10 and kss_eth < -1.92 and kss_sol < -1.92):
            start_idx += trading_bars
            continue

        trade_spread_eth = trade["btc"] - (beta_eth * trade["eth"])
        trade_spread_sol = trade["btc"] - (beta_sol * trade["sol"])

        dist_eth = _fit_distribution(spread_eth.to_numpy(dtype=float))
        dist_sol = _fit_distribution(spread_sol.to_numpy(dtype=float))
        u_form = np.column_stack(
            [
                np.clip(dist_eth["dist"].cdf(spread_eth.to_numpy(dtype=float), *dist_eth["params"]), 1e-6, 1 - 1e-6),
                np.clip(dist_sol["dist"].cdf(spread_sol.to_numpy(dtype=float), *dist_sol["params"]), 1e-6, 1 - 1e-6),
            ]
        )
        copula_fit = _fit_best_copula(u_form)

        u_trade_1 = np.clip(dist_eth["dist"].cdf(trade_spread_eth.to_numpy(dtype=float), *dist_eth["params"]), 1e-6, 1 - 1e-6)
        u_trade_2 = np.clip(dist_sol["dist"].cdf(trade_spread_sol.to_numpy(dtype=float), *dist_sol["params"]), 1e-6, 1 - 1e-6)
        h1, h2 = _conditional_probs(copula_fit["name"], copula_fit["obj"], u_trade_1, u_trade_2)

        weight_eth = abs(beta_eth)
        weight_sol = abs(beta_sol)
        scale = max(weight_eth + weight_sol, 1e-12)
        w_eth = weight_eth / scale
        w_sol = weight_sol / scale

        sides = {1: "long_sol_short_eth", -1: "long_eth_short_sol"}
        wanted = copula_states(h1, h2, alpha1=alpha1, alpha2=alpha2)
        # Decided at the close of a bar and traded one bar later: the close that gave the signal can
        # no longer be had. The last bar closes whatever is open.
        held = np.concatenate(([0], wanted[:-1]))
        held[-1] = 0
        entry_ts = None
        for i in range(1, len(trade)):
            ts = pd.Timestamp(trade["dt"].iloc[i], tz="UTC")
            if held[i - 1] != 0:
                spread = (w_sol * float(returns.loc[ts, "sol_ret"])) - (w_eth * float(returns.loc[ts, "eth_ret"]))
                portfolio_rets.loc[ts] += held[i - 1] * spread
            if held[i] == held[i - 1]:
                continue
            if held[i - 1] != 0:
                portfolio_rets.loc[ts] -= 2.0 * fee_rate
                trades.append({"entry": str(entry_ts), "exit": str(ts), "side": sides[int(held[i - 1])]})
            if held[i] != 0:
                portfolio_rets.loc[ts] -= 2.0 * fee_rate
                entry_ts = ts

        start_idx += trading_bars

    equity = (1.0 + portfolio_rets).cumprod() * 100_000.0
    stats_map = _equity_metrics(equity, periods_per_year=365.0 * 24.0 * 12.0)
    return {
        "strategy": "copula_pairs_reduced_universe_native",
        "paper": "Copula-based trading of cointegrated cryptocurrency Pairs (Financial Innovation, 2025)",
        "mode": "reduced_universe_native_method",
        "timeframe": "5m",
        "universe": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "equity": equity,
        "trade_count": len(trades),
        "trades": trades,
        "diagnostics": diagnostics,
        "copula_rules": {"alpha1": alpha1, "alpha2": alpha2, "fee_bps_per_leg": fee_bps},
        "notes": [
            "Universe reduced to BTC/ETH/SOL because only these symbols are available locally.",
            "Common-BTC spread-pair logic collapses to an ETH/SOL relative-value trade after BTC cancellation.",
        ],
        **stats_map,
    }


@dataclass(frozen=True)
class MomentumWeek:
    rebalance_day: pd.Timestamp  # traded at this day's close
    hold_end: pd.Timestamp
    winner: str
    loser: str
    scale: float  # from the weeks before this one
    raw_return: float | None  # None while the week is not over


def momentum_weeks(prices: pd.DataFrame, *, lookback_weeks: int) -> List[MomentumWeek]:
    """Which coins to hold each week and how much, from daily closes up to each rebalance.

    The size aims at a steady risk and comes from the returns of the last ``lookback_weeks`` weeks
    that are over. The return of the week that is about to begin is not among them.
    """
    weeks: List[MomentumWeek] = []
    past: List[float] = []
    for rebalance_day in prices.index[31::7]:
        formation_end = rebalance_day - pd.Timedelta(days=2)
        formation_start = formation_end - pd.Timedelta(days=30)
        hold_end = rebalance_day + pd.Timedelta(days=6)
        if formation_start not in prices.index or formation_end not in prices.index:
            continue
        ranked = (prices.loc[formation_end] / prices.loc[formation_start] - 1.0).sort_values()
        loser, winner = str(ranked.index[0]), str(ranked.index[-1])
        scale = 1.0
        if len(past) >= lookback_weeks:
            recent = np.asarray(past[-lookback_weeks:], dtype=float)
            sigma_pct = float(np.sqrt(np.mean((recent * 100.0) ** 2)))
            scale = 10.0 / sigma_pct if sigma_pct > 1e-12 else 1.0
        made = None
        if hold_end in prices.index:
            change = prices.loc[hold_end] / prices.loc[rebalance_day] - 1.0
            made = float(0.5 * change[winner] - 0.5 * change[loser])
            past.append(made)
        weeks.append(MomentumWeek(rebalance_day, hold_end, winner, loser, scale, made))
    return weeks


def run_vol_managed_momentum_reduced(
    btc_1m: pd.DataFrame,
    eth_1m: pd.DataFrame,
    sol_1m: pd.DataFrame,
) -> Dict[str, Any]:
    def _daily_close(df: pd.DataFrame, name: str) -> pd.Series:
        return df.set_index("dt")["close"].resample("1D").last().dropna().rename(name)

    prices = pd.concat(
        [
            _daily_close(btc_1m, "BTCUSDT"),
            _daily_close(eth_1m, "ETHUSDT"),
            _daily_close(sol_1m, "SOLUSDT"),
        ],
        axis=1,
    ).dropna()

    scaled_weeklies: Dict[int, List[Tuple[pd.Timestamp, float]]] = {4: [], 8: [], 12: []}
    selections: List[Dict[str, Any]] = []
    for j in scaled_weeklies:
        weeks = momentum_weeks(prices, lookback_weeks=j)
        done = [week for week in weeks if week.raw_return is not None]
        scaled_weeklies[j] = [(week.hold_end, float(week.scale * week.raw_return)) for week in done]
        selections = [
            {
                "rebalance_day": str(week.rebalance_day),
                "winner": week.winner,
                "loser": week.loser,
                "raw_weekly_return": float(week.raw_return),
            }
            for week in done
        ]

    variants: Dict[str, Any] = {}
    for j, rows in scaled_weeklies.items():
        if not rows:
            continue
        idx = pd.DatetimeIndex([t for t, _ in rows], tz="UTC")
        equity = (1.0 + pd.Series([r for _, r in rows], index=idx)).cumprod() * 100_000.0
        variants[f"j{j}"] = {"equity": equity, **_equity_metrics(equity, periods_per_year=52.0), "trade_count": len(rows)}

    chosen_key = "j8"  # the middle one, fixed beforehand; the best one is only known afterwards
    chosen = variants[chosen_key]
    return {
        "strategy": "vol_managed_crypto_momentum_reduced_native",
        "paper": "Cryptocurrency momentum has (not) its moments (FMPM, 2025)",
        "mode": "reduced_universe_native_method",
        "timeframe": "weekly_from_daily",
        "universe": ["BTCUSDT", "ETHUSDT", "SOLUSDT"],
        "reported_variant": chosen_key,
        "variants": {k: {kk: vv for kk, vv in v.items() if kk != "equity"} for k, v in variants.items()},
        "equity": chosen["equity"],
        "trade_count": int(chosen["trade_count"]),
        "selections": selections,
        "notes": [
            "Paper requires top-30 market-cap universe; local run is reduced to BTC/ETH/SOL only.",
            "Formation uses 30 calendar days, skips 1 day, holds for 1 week, and applies c=10 volatility scaling.",
        ],
        "total_return": chosen["total_return"],
        "sharpe": chosen["sharpe"],
        "max_drawdown": chosen["max_drawdown"],
    }


def _write_strategy_result(run_dir: Path, payload: Dict[str, Any]) -> Tuple[Path, Path]:
    strategy = str(payload["strategy"])
    eq = payload["equity"]
    result_payload = {k: v for k, v in payload.items() if k != "equity"}
    result_payload["equity_points"] = [{"ts": ts.isoformat(), "equity": float(val)} for ts, val in eq.items()]

    out_dir = run_dir / strategy
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "result.json"
    plot_path = out_dir / "equity.png"
    result_path.write_text(json.dumps(_json_default(result_payload), indent=2), encoding="utf-8")
    _plot_equity({strategy: eq}, title=f"{strategy} equity", out_path=plot_path)
    return result_path, plot_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run native exact-paper method backtests on local cached bars.")
    parser.add_argument("--start", default="2025-11-01")
    parser.add_argument("--end", default="2026-03-05")
    args = parser.parse_args()

    start_day = str(args.start)
    end_day = str(args.end)

    btc_1m = _load_cached_bars("BTCUSDT", "1m", start_day, end_day)
    eth_1m = _load_cached_bars("ETHUSDT", "1m", start_day, end_day)
    sol_1m = _load_cached_bars("SOLUSDT", "1m", start_day, end_day)
    btc_5m = _load_cached_bars("BTCUSDT", "5m", start_day, end_day)
    eth_5m = _load_cached_bars("ETHUSDT", "5m", start_day, end_day)
    sol_5m = _load_cached_bars("SOLUSDT", "5m", start_day, end_day)

    run_stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    run_dir = RESULTS_DIR / f"paper_exact_native_{run_stamp}"
    run_dir.mkdir(parents=True, exist_ok=True)

    strategy_payloads = [
        run_dynamic_grid(
            btc_1m=btc_1m,
            grid_sizes=[0.005, 0.01, 0.015, 0.02, 0.03, 0.05, 0.07, 0.1],
            grid_half_list=[2, 3, 5, 7, 10],
        ),
        run_copula_pairs_reduced(btc_5m=btc_5m, eth_5m=eth_5m, sol_5m=sol_5m),
        run_vol_managed_momentum_reduced(btc_1m=btc_1m, eth_1m=eth_1m, sol_1m=sol_1m),
    ]

    rows: List[StrategyRun] = []
    combined: Dict[str, pd.Series] = {}
    for payload in strategy_payloads:
        result_path, plot_path = _write_strategy_result(run_dir, payload)
        combined[str(payload["strategy"])] = payload["equity"]
        rows.append(
            StrategyRun(
                strategy=str(payload["strategy"]),
                paper=str(payload["paper"]),
                mode=str(payload["mode"]),
                universe=list(payload["universe"]),
                timeframe=str(payload["timeframe"]),
                total_return=float(payload["total_return"]),
                sharpe=float(payload["sharpe"]),
                max_drawdown=float(payload["max_drawdown"]),
                trade_count=int(payload["trade_count"]),
                start=start_day,
                end=end_day,
                result_file=str(result_path),
                plot_file=str(plot_path),
                notes=list(payload["notes"]),
            )
        )

    combined_plot = run_dir / "combined_equity.png"
    _plot_equity(combined, "Native paper-method equity curves", combined_plot)

    summary = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "start": start_day,
        "end": end_day,
        "rows": [asdict(row) for row in rows],
        "combined_plot": str(combined_plot),
        "notes": [
            "This run follows the paper methodology more closely than the previous indicator substitution path.",
            "Dynamic Grid uses the paper's public code structure.",
            "Copula Pairs and Volatility-Managed Momentum are reduced-universe runs because only BTC/ETH/SOL exist locally.",
        ],
    }
    summary_json = run_dir / "summary.json"
    summary_md = run_dir / "summary.md"
    summary_json.write_text(json.dumps(_json_default(summary), indent=2), encoding="utf-8")

    md_lines = [
        "# Native Paper-Method Backtests",
        "",
        f"Summary JSON: `{summary_json}`",
        "",
        "| Strategy | Mode | TF | Return | Sharpe | Max DD | Trades |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for row in rows:
        md_lines.append(
            f"| {row.strategy} | {row.mode} | {row.timeframe} | {row.total_return:.6f} | {row.sharpe:.4f} | {row.max_drawdown:.6f} | {row.trade_count} |"
        )
    summary_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    latest_json = RESULTS_DIR / "latest_paper_exact_native_summary.json"
    latest_md = RESULTS_DIR / "latest_paper_exact_native_summary.md"
    latest_json.write_text(summary_json.read_text(encoding="utf-8"), encoding="utf-8")
    latest_md.write_text(summary_md.read_text(encoding="utf-8"), encoding="utf-8")

    print(json.dumps(summary, indent=2, default=_json_default))


if __name__ == "__main__":
    main()
