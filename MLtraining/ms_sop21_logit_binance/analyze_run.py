from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from statistics import mean


def _load_jsonl(path: Path) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return rows


def _latest_run_dir(base: Path) -> Path:
    candidates = [p for p in base.glob("*") if p.is_dir()]
    if not candidates:
        raise FileNotFoundError(f"No run directories found under {base}")
    return sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[0]


def _fmean(values: list[float]) -> float:
    return float(mean(values)) if values else 0.0


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze ms_sop21 paper run orderflow + trades")
    parser.add_argument("--run_dir", default="latest", help="Path to run dir or 'latest'")
    parser.add_argument("--root", default="runs", help="Runs root when --run_dir=latest")
    args = parser.parse_args()

    if args.run_dir == "latest":
        run_dir = _latest_run_dir(Path(args.root))
    else:
        run_dir = Path(args.run_dir)
    if not run_dir.exists():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    decisions = _load_jsonl(run_dir / "decisions.jsonl")
    trades = _load_jsonl(run_dir / "trades.jsonl")
    events = _load_jsonl(run_dir / "events.jsonl")
    summary_path = run_dir / "summary.json"
    run_summary = {}
    if summary_path.exists():
        try:
            payload = json.loads(summary_path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                run_summary = payload
        except json.JSONDecodeError:
            run_summary = {}

    reasons = Counter(str(r.get("reason", "")) for r in decisions)
    trade_reasons = Counter(str(r.get("reason", "")) for r in trades if r.get("type") == "closed_trade")
    driver_counts = Counter(str(r.get("top_driver", "")) for r in decisions if str(r.get("top_driver", "")))
    direction_labels = Counter(str(r.get("direction_label", "")) for r in decisions if str(r.get("direction_label", "")))

    ofi60 = [float(r.get("ofi_60", 0.0)) for r in decisions]
    hawkes = [float(r.get("hawkes_imb_60", 0.0)) for r in decisions]
    mp = [float(r.get("micropressure_60", 0.0)) for r in decisions]
    rv300 = [float(r.get("rv_300", 0.0)) for r in decisions]
    latency = [float(r.get("latency_ewma_ms", 0.0)) for r in decisions if "latency_ewma_ms" in r]

    paper_micro = [float(r.get("paper_micro_signal", 0.0)) for r in decisions]
    paper_nn = [float(r.get("paper_nn_signal", 0.0)) for r in decisions]
    paper_lasso = [float(r.get("paper_lasso_signal", 0.0)) for r in decisions]
    paper_ens = [float(r.get("paper_ensemble_signal", 0.0)) for r in decisions]
    paper_score = [float(r.get("paper_ensemble_score", 0.0)) for r in decisions]

    opened = [t for t in trades if t.get("type") == "open_trade"]
    closed = [t for t in trades if t.get("type") == "closed_trade"]
    entry_driver_counts = Counter(
        str(t.get("entry_reason_detail", {}).get("top_driver", ""))
        for t in opened
        if isinstance(t.get("entry_reason_detail", {}), dict) and str(t.get("entry_reason_detail", {}).get("top_driver", ""))
    )
    pnls = [float(t.get("realized_pnl", 0.0)) for t in closed]
    wins = sum(1 for p in pnls if p > 0)
    holds_s = [max(0.0, (float(t.get("exit_ts_ms", 0.0)) - float(t.get("entry_ts_ms", 0.0))) / 1000.0) for t in closed]
    long_count = sum(1 for t in closed if int(t.get("direction", 0)) > 0)
    short_count = sum(1 for t in closed if int(t.get("direction", 0)) < 0)
    open_long_count = sum(1 for t in opened if int(t.get("direction", 0)) > 0)
    open_short_count = sum(1 for t in opened if int(t.get("direction", 0)) < 0)

    summary = {
        "run_dir": str(run_dir.resolve()),
        "events": len(events),
        "decisions": len(decisions),
        "trade_events": len(trades),
        "opened_trades": len(opened),
        "closed_trades": len(closed),
        "total_pnl": float(sum(pnls)),
        "realized_pnl_total_run": float(run_summary.get("realized_pnl_total", 0.0)),
        "win_rate": float((wins / len(pnls)) if pnls else 0.0),
        "avg_trade_pnl": _fmean(pnls),
        "avg_hold_s": _fmean(holds_s),
        "long_trades": int(long_count),
        "short_trades": int(short_count),
        "open_long_trades": int(open_long_count),
        "open_short_trades": int(open_short_count),
        "decision_reasons_top10": reasons.most_common(10),
        "trade_reasons_top10": trade_reasons.most_common(10),
        "decision_direction_labels": direction_labels.most_common(10),
        "decision_top_drivers": driver_counts.most_common(10),
        "entry_top_drivers": entry_driver_counts.most_common(10),
        "orderflow": {
            "ofi60_mean": _fmean(ofi60),
            "hawkes_imb_60_mean": _fmean(hawkes),
            "micropressure_60_mean": _fmean(mp),
            "rv_300_mean": _fmean(rv300),
            "latency_ewma_ms_mean": _fmean(latency),
        },
        "paper_signals": {
            "micro_nonzero": int(sum(1 for x in paper_micro if abs(x) > 0)),
            "nn_nonzero": int(sum(1 for x in paper_nn if abs(x) > 0)),
            "lasso_nonzero": int(sum(1 for x in paper_lasso if abs(x) > 0)),
            "ensemble_nonzero": int(sum(1 for x in paper_ens if abs(x) > 0)),
            "ensemble_score_mean": _fmean(paper_score),
        },
    }

    out_path = run_dir / "analysis_summary.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print(f"Run dir: {summary['run_dir']}")
    print(f"Decisions: {summary['decisions']}")
    print(f"Trade events: {summary['trade_events']} (opened={summary['opened_trades']} closed={summary['closed_trades']})")
    print(f"Closed trades: {summary['closed_trades']}")
    print(f"Total PnL: {summary['total_pnl']:.6f}")
    print(f"Run realized PnL: {summary['realized_pnl_total_run']:.6f}")
    print(f"Win rate: {summary['win_rate']:.2%}")
    print(f"Avg hold: {summary['avg_hold_s']:.2f}s")
    print(f"Open directions: long={summary['open_long_trades']} short={summary['open_short_trades']}")
    print(
        "Orderflow means: "
        f"ofi60={summary['orderflow']['ofi60_mean']:.4f} "
        f"hawkes={summary['orderflow']['hawkes_imb_60_mean']:.4f} "
        f"mp60={summary['orderflow']['micropressure_60_mean']:.6f} "
        f"rv300={summary['orderflow']['rv_300_mean']:.6f} "
        f"lat_ms={summary['orderflow']['latency_ewma_ms_mean']:.2f}"
    )
    print(
        "Paper signal activity: "
        f"micro={summary['paper_signals']['micro_nonzero']} "
        f"nn={summary['paper_signals']['nn_nonzero']} "
        f"lasso={summary['paper_signals']['lasso_nonzero']} "
        f"ens={summary['paper_signals']['ensemble_nonzero']}"
    )
    print(f"Top decision drivers: {summary['decision_top_drivers']}")
    print(f"Top entry drivers: {summary['entry_top_drivers']}")
    print(f"Wrote: {out_path}")


if __name__ == "__main__":
    main()
