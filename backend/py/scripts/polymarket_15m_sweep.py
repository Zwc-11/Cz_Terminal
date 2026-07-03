from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import List

from bmxbt.config import load_settings
from bmxbt.research.polymarket_15m_direction import run_optimizer, run_backtest


def _parse_list(value: str, cast_fn) -> List:
    items = [item.strip() for item in value.split(",") if item.strip()]
    return [cast_fn(item) for item in items]


def main() -> None:
    parser = argparse.ArgumentParser(description="Polymarket 15m direction sweep")
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--start", required=True)
    parser.add_argument("--end", required=True)
    parser.add_argument("--weekday_mode", default="utc_weekend", choices=["utc_weekend", "ny_weekend", "cme_closed"])
    parser.add_argument("--k_values", default="0,1,2,3,4,5,6,7,8,9,10,11,12,13,14")
    parser.add_argument("--min_body_bps", default="0")
    parser.add_argument("--min_volume_quantile", default="0")
    parser.add_argument("--train_end", default=None)
    parser.add_argument("--output_dir", default="outputs")
    args = parser.parse_args()

    settings = load_settings()
    k_values = _parse_list(args.k_values, int)
    min_body = _parse_list(args.min_body_bps, float)
    min_vol = _parse_list(args.min_volume_quantile, float)

    results = run_optimizer(
        settings=settings,
        symbol=args.symbol,
        start=args.start,
        end=args.end,
        k_values=k_values,
        min_body_bps_values=min_body,
        min_volume_quantile_values=min_vol,
        weekday_mode=args.weekday_mode,
        train_end=args.train_end,
    )

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    summary_path = output_dir / "polymarket15m_summary.json"
    ranked_path = output_dir / "polymarket15m_ranked.csv"
    heatmap_path = output_dir / "polymarket15m_heatmap.csv"

    summary_path.write_text(json.dumps(results, indent=2), encoding="utf-8")

    ranked_rows = results.get("ranked", [])
    if ranked_rows:
        headers = [
            "k",
            "min_body_bps",
            "min_volume_quantile",
            "train_accuracy",
            "train_accuracy_uplift",
            "test_accuracy",
            "test_accuracy_uplift",
        ]
        with ranked_path.open("w", encoding="utf-8") as handle:
            handle.write(",".join(headers) + "\n")
            for row in ranked_rows:
                train = row["train"]
                test = row["test"]
                handle.write(
                    f"{row['k']},{row['min_body_bps']},{row['min_volume_quantile']},"
                    f"{train['accuracy']:.6f},{train['accuracy_uplift']:.6f},"
                    f"{test['accuracy']:.6f},{test['accuracy_uplift']:.6f}\n"
                )

    # Heatmap format: k,min_body_bps,min_volume_quantile,train_uplift
    if ranked_rows:
        with heatmap_path.open("w", encoding="utf-8") as handle:
            handle.write("k,min_body_bps,min_volume_quantile,train_accuracy_uplift\n")
            for row in ranked_rows:
                handle.write(
                    f"{row['k']},{row['min_body_bps']},{row['min_volume_quantile']},"
                    f"{row['train']['accuracy_uplift']:.6f}\n"
                )

    # Also emit a single-run backtest for the best combo for convenience
    if results.get("best"):
        best = results["best"]
        single = run_backtest(
            settings=settings,
            symbol=args.symbol,
            start=args.start,
            end=args.end,
            k=best["k"],
            min_body_bps=best["min_body_bps"],
            min_volume_quantile=best["min_volume_quantile"],
            weekday_mode=args.weekday_mode,
        )
        (output_dir / "polymarket15m_best.json").write_text(
            json.dumps(single, indent=2), encoding="utf-8"
        )

    print(f"Saved summary to {summary_path}")
    print(f"Saved ranked table to {ranked_path}")
    print(f"Saved heatmap to {heatmap_path}")


if __name__ == "__main__":
    main()
