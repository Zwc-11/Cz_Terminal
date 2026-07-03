from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _sanitize(text: str) -> str:
    out = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in text.strip().lower())
    return out or "plot"


def _result_file_for_row(row: Dict[str, Any]) -> Path:
    run_dir = Path(str(row["run_dir"]))
    summary_path = run_dir / "summary.json"
    summary = _load_json(summary_path)
    strategy = str(row["strategy"])
    for srow in summary.get("rows", []):
        if str(srow.get("strategy", "")) == strategy:
            rf = Path(str(srow.get("result_file", "")))
            if rf.exists():
                return rf
            # fallback: local result file name
            rf2 = run_dir / f"{strategy}_result.json"
            if rf2.exists():
                return rf2
    raise FileNotFoundError(f"Could not resolve result file for strategy={strategy} in {summary_path}")


def _to_side_sign(v: str) -> int:
    s = str(v).lower()
    if "long" in s or "buy" in s:
        return 1
    if "short" in s or "sell" in s:
        return -1
    return 0


def _plot_one(
    row: Dict[str, Any],
    result_payload: Dict[str, Any],
    out_png: Path,
) -> None:
    eq_rows: List[Dict[str, Any]] = result_payload.get("equity", [])
    if not eq_rows:
        raise ValueError(f"No equity data for {row['strategy']} ({row['symbol']} {row['timeframe']})")

    eq_df = pd.DataFrame(eq_rows)
    eq_df["ts"] = pd.to_numeric(eq_df["ts"], errors="coerce").fillna(0).astype("int64")
    eq_df["equity"] = pd.to_numeric(eq_df["equity"], errors="coerce").fillna(0.0).astype("float64")
    if "drawdown" in eq_df.columns:
        eq_df["drawdown"] = pd.to_numeric(eq_df["drawdown"], errors="coerce").fillna(0.0).astype("float64")
    else:
        run_max = eq_df["equity"].cummax().replace(0.0, np.nan)
        eq_df["drawdown"] = (eq_df["equity"] / run_max - 1.0).fillna(0.0)
    eq_df["dt"] = pd.to_datetime(eq_df["ts"], unit="ms", utc=True)

    trades = result_payload.get("trades", [])
    if trades:
        tr = pd.DataFrame(trades)
    else:
        tr = pd.DataFrame(columns=["ts_entry", "side"])
    tr["ts_entry"] = pd.to_numeric(tr.get("ts_entry", 0), errors="coerce").fillna(0).astype("int64")
    tr["side_sign"] = tr.get("side", "").map(_to_side_sign).astype("int8")
    tr = tr[tr["ts_entry"] > 0].copy()

    entry_long_dt = pd.Series(dtype="datetime64[ns, UTC]")
    entry_short_dt = pd.Series(dtype="datetime64[ns, UTC]")
    entry_long_eq = np.array([], dtype=np.float64)
    entry_short_eq = np.array([], dtype=np.float64)
    if not tr.empty:
        eq_ts = eq_df["ts"].to_numpy(dtype=np.int64)
        idx = np.searchsorted(eq_ts, tr["ts_entry"].to_numpy(dtype=np.int64))
        idx = np.clip(idx, 0, len(eq_ts) - 1)
        tr["eq_idx"] = idx
        tr["eq_dt"] = eq_df["dt"].iloc[idx].to_numpy()
        tr["eq_val"] = eq_df["equity"].iloc[idx].to_numpy()
        long_mask = tr["side_sign"] > 0
        short_mask = tr["side_sign"] < 0
        if long_mask.any():
            entry_long_dt = tr.loc[long_mask, "eq_dt"]
            entry_long_eq = tr.loc[long_mask, "eq_val"].to_numpy(dtype=np.float64)
        if short_mask.any():
            entry_short_dt = tr.loc[short_mask, "eq_dt"]
            entry_short_eq = tr.loc[short_mask, "eq_val"].to_numpy(dtype=np.float64)

    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(16, 8.8),
        gridspec_kw={"height_ratios": [3.2, 1.15]},
        sharex=True,
    )

    ax1.plot(eq_df["dt"], eq_df["equity"], color="#0ea5e9", linewidth=1.3, label="Equity")
    if entry_long_dt.size > 0:
        ax1.scatter(entry_long_dt, entry_long_eq, marker="^", s=12, color="#22c55e", alpha=0.65, label="Long entry")
    if entry_short_dt.size > 0:
        ax1.scatter(entry_short_dt, entry_short_eq, marker="v", s=12, color="#ef4444", alpha=0.65, label="Short entry")
    ax1.grid(True, alpha=0.25)
    ax1.set_ylabel("Equity (USD)")
    ax1.legend(loc="upper left", fontsize=8, ncols=3)

    title = (
        f"{row['symbol']} {row['timeframe']} | {row['strategy']} | "
        f"ret={float(row['total_return'])*100:.2f}% sharpe={float(row['sharpe']):.4f} "
        f"mdd={float(row['max_drawdown'])*100:.2f}% pf={float(row['profit_factor']):.4f} "
        f"trades={int(row['trades'])}"
    )
    ax1.set_title(title, fontsize=10)

    ax2.plot(eq_df["dt"], eq_df["drawdown"] * 100.0, color="#f59e0b", linewidth=1.0)
    ax2.fill_between(eq_df["dt"], eq_df["drawdown"] * 100.0, 0.0, color="#f59e0b", alpha=0.2)
    ax2.axhline(0.0, color="#64748b", linewidth=0.8, alpha=0.8)
    ax2.grid(True, alpha=0.25)
    ax2.set_ylabel("Drawdown %")
    ax2.set_xlabel("UTC Time")
    ax2.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))

    fig.autofmt_xdate()
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate one graph per fair-cost backtest row.")
    parser.add_argument(
        "--matrix-summary",
        default="Backtesting/results/fair_costs_matrix_summary.json",
        help="Path to fair_costs_matrix_summary.json",
    )
    parser.add_argument(
        "--out-dir",
        default="Backtesting/results/plots/fair_costs_each_backtest",
        help="Output directory for per-backtest graphs",
    )
    args = parser.parse_args()

    summary_path = Path(args.matrix_summary)
    rows = _load_json(summary_path)
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"No rows found in {summary_path}")

    out_dir = Path(args.out_dir)
    generated: List[Dict[str, Any]] = []
    for row in rows:
        result_file = _result_file_for_row(row)
        payload = _load_json(result_file)
        tag = f"{_sanitize(str(row['symbol']))}_{_sanitize(str(row['timeframe']))}_{_sanitize(str(row['strategy']))}"
        out_png = out_dir / f"{tag}.png"
        _plot_one(row=row, result_payload=payload, out_png=out_png)
        generated.append(
            {
                "symbol": row["symbol"],
                "timeframe": row["timeframe"],
                "strategy": row["strategy"],
                "plot_file": str(out_png),
                "result_file": str(result_file),
            }
        )
        print(f"Generated: {out_png}")

    meta_path = out_dir / "fair_costs_each_backtest_plots_meta.json"
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps({"rows": generated}, indent=2), encoding="utf-8")
    print(f"Metadata: {meta_path}")


if __name__ == "__main__":
    main()
