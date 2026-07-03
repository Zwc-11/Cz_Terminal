from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


@dataclass
class StrategySeries:
    symbol: str
    strategy: str
    total_return: float
    sharpe: float
    max_drawdown: float
    profit_factor: float
    trade_count: int
    dataset_start: str
    dataset_end: str
    equity_dt: pd.Series
    equity_usd: np.ndarray
    equity_idx: np.ndarray


def _load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _resolve_result_path(result_file: str, summary_path: Path) -> Path:
    p = Path(result_file)
    if p.exists():
        return p
    if not p.is_absolute():
        alt = summary_path.parent / p
        if alt.exists():
            return alt
    fname = p.name
    hits = list((summary_path.parents[1] / "results").glob(f"**/{fname}"))
    if hits:
        return hits[0]
    return p


def _collect_series(summary_path: Path, strategies: List[str]) -> List[StrategySeries]:
    summary = _load_json(summary_path)
    symbol = str(summary.get("symbol", "")).upper().strip()
    dataset_start = str(summary.get("dataset_start", ""))
    dataset_end = str(summary.get("dataset_end", ""))
    rows = summary.get("rows", [])
    out: List[StrategySeries] = []
    wanted = set(strategies)
    for row in rows:
        strategy = str(row.get("strategy", "")).strip()
        if wanted and strategy not in wanted:
            continue
        result_path = _resolve_result_path(str(row.get("result_file", "")), summary_path)
        if not result_path.exists():
            continue
        payload = _load_json(result_path)
        eq_rows = payload.get("equity", [])
        if not eq_rows:
            continue
        eq_df = pd.DataFrame(eq_rows)
        eq_df["ts"] = eq_df["ts"].astype("int64")
        eq_df["equity"] = eq_df["equity"].astype("float64")
        eq_df = eq_df.sort_values("ts").reset_index(drop=True)
        eq_base = float(eq_df["equity"].iloc[0]) if not eq_df.empty else 1.0
        eq_idx = (eq_df["equity"] / eq_base) * 100.0 if eq_base != 0.0 else eq_df["equity"].to_numpy()
        out.append(
            StrategySeries(
                symbol=symbol,
                strategy=strategy,
                total_return=float(row.get("total_return", 0.0)),
                sharpe=float(row.get("sharpe", 0.0)),
                max_drawdown=float(row.get("max_drawdown", 0.0)),
                profit_factor=float(row.get("profit_factor", 0.0)),
                trade_count=int(row.get("trade_count", 0)),
                dataset_start=dataset_start,
                dataset_end=dataset_end,
                equity_dt=pd.to_datetime(eq_df["ts"], unit="ms", utc=True),
                equity_usd=eq_df["equity"].to_numpy(dtype=np.float64),
                equity_idx=np.asarray(eq_idx, dtype=np.float64),
            )
        )
    return out


def _style(ax: plt.Axes) -> None:
    ax.set_facecolor("#0f172a")
    ax.grid(True, alpha=0.25, color="#64748b")
    for sp in ax.spines.values():
        sp.set_color("#475569")


def _plot_compare(series: List[StrategySeries], out_png: Path) -> None:
    by_strategy: Dict[str, List[StrategySeries]] = {}
    for s in series:
        by_strategy.setdefault(s.strategy, []).append(s)

    strategies = sorted(by_strategy.keys())
    n = len(strategies)
    if n == 0:
        raise ValueError("No strategy series to plot")
    fig, axes = plt.subplots(n, 2, figsize=(18, 6 * n), facecolor="#020617", squeeze=False)
    palette = {
        "BTCUSDT": "#f59e0b",
        "ETHUSDT": "#60a5fa",
        "SOLUSDT": "#34d399",
    }

    for i, strategy in enumerate(strategies):
        ax_idx = axes[i][0]
        ax_usd = axes[i][1]
        _style(ax_idx)
        _style(ax_usd)
        rows = sorted(by_strategy[strategy], key=lambda x: x.symbol)
        for r in rows:
            color = palette.get(r.symbol, None)
            label = f"{r.symbol} ({r.dataset_start} -> {r.dataset_end})"
            ax_idx.plot(r.equity_dt, r.equity_idx, linewidth=1.25, label=label, color=color)
            ax_usd.plot(r.equity_dt, r.equity_usd, linewidth=1.25, label=label, color=color)
        ax_idx.set_title(f"{strategy} | Equity Index (100=start)", color="#e2e8f0")
        ax_usd.set_title(f"{strategy} | Equity (USD)", color="#e2e8f0")
        ax_idx.set_ylabel("Index")
        ax_usd.set_ylabel("USD")
        ax_idx.legend(loc="upper left", fontsize=8)
        ax_usd.legend(loc="upper left", fontsize=8)
        ax_idx.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        ax_usd.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))

    axes[-1][0].set_xlabel("UTC Time")
    axes[-1][1].set_xlabel("UTC Time")
    fig.autofmt_xdate()
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180, bbox_inches="tight")
    plt.close(fig)


def _write_summary(series: List[StrategySeries], out_json: Path, out_md: Path) -> None:
    rows = [
        {
            "symbol": s.symbol,
            "strategy": s.strategy,
            "dataset_start": s.dataset_start,
            "dataset_end": s.dataset_end,
            "total_return": s.total_return,
            "sharpe": s.sharpe,
            "max_drawdown": s.max_drawdown,
            "profit_factor": s.profit_factor,
            "trade_count": s.trade_count,
        }
        for s in sorted(series, key=lambda x: (x.strategy, x.symbol))
    ]
    out_json.write_text(json.dumps({"rows": rows}, indent=2), encoding="utf-8")

    lines = [
        "# Cross-Symbol Strategy Comparison",
        "",
        "| Strategy | Symbol | Window | Trades | Return | Sharpe | Max DD | PF |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            "| {strategy} | {symbol} | {dataset_start} -> {dataset_end} | {trade_count} | {total_return:.6f} | {sharpe:.4f} | {max_drawdown:.6f} | {profit_factor:.4f} |".format(
                **r
            )
        )
    out_md.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare BTC/ETH/SOL strategy results from summary files")
    parser.add_argument(
        "--summaries",
        nargs="+",
        required=True,
        help="Summary JSON files (one per symbol run).",
    )
    parser.add_argument(
        "--strategies",
        nargs="*",
        default=[
            "explainable_microstructure_2602_00776",
            "nn_trading_1007_s00500_025_10980_7",
        ],
        help="Strategy names to include.",
    )
    parser.add_argument(
        "--output-dir",
        default="Backtesting/results/plots/symbol_compare",
        help="Output directory for compare artifacts.",
    )
    parser.add_argument(
        "--tag",
        default="btc_eth_sol",
        help="Filename tag.",
    )
    args = parser.parse_args()

    all_series: List[StrategySeries] = []
    for s in args.summaries:
        all_series.extend(_collect_series(Path(s), list(args.strategies)))
    if not all_series:
        raise ValueError("No comparable series found from provided summaries")

    out_dir = Path(args.output_dir)
    tag = str(args.tag).strip().lower()
    plot_path = out_dir / f"{tag}_equity_compare.png"
    json_path = out_dir / f"{tag}_comparison.json"
    md_path = out_dir / f"{tag}_comparison.md"

    _plot_compare(all_series, plot_path)
    _write_summary(all_series, json_path, md_path)

    meta = {
        "plot": str(plot_path),
        "summary_json": str(json_path),
        "summary_md": str(md_path),
        "summaries": [str(Path(x)) for x in args.summaries],
        "strategies": list(args.strategies),
    }
    meta_path = out_dir / f"{tag}_meta.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Comparison plot: {plot_path}")
    print(f"Comparison JSON: {json_path}")
    print(f"Comparison MD: {md_path}")
    print(f"Meta: {meta_path}")


if __name__ == "__main__":
    main()
