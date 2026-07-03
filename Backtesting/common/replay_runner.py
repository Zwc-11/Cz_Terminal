from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

import json
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SRC = REPO_ROOT / "backend" / "py" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from bmxbt.config import load_settings  # noqa: E402
from bmxbt.engine.replay import (  # noqa: E402
    FillModel,
    MarketFillModel,
    MarketReplayEngine,
    ReplayConfig,
    estimate_event_counts,
    iter_snapshot_events,
    iter_trade_events,
    load_python_strategy,
)
from bmxbt.utils import parse_datetime_range, parse_tf_to_ms, to_ms  # noqa: E402


@dataclass
class ReplayRun:
    strategy_name: str
    run_id: str
    result: Dict[str, Any]
    output_path: Path


def _ts(dt: datetime | str) -> int:
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def run_replay_with_source(
    *,
    strategy_name: str,
    strategy_source_path: Path,
    strategy_params: Dict[str, Any],
    symbol: str,
    start: str,
    end: str,
    bar_interval: str,
    fees_bps: float,
    run_output_dir: Path,
    fill_model: str = "conservative",
    market_fill: str = "depth",
    slippage_bps: float = 0.0,
    max_leverage: float = 1.0,
    include_snapshots: bool = True,
) -> ReplayRun:
    settings = load_settings()
    start_dt, end_dt = parse_datetime_range(start, end)
    start_ms = to_ms(start_dt)
    end_ms = to_ms(end_dt)

    stats = estimate_event_counts(settings, symbol, start_ms, end_ms)
    strategy_source = strategy_source_path.read_text(encoding="utf-8")
    strategy = load_python_strategy(strategy_source, strategy_params)

    config = ReplayConfig(
        symbol=symbol,
        start_ts=start_ms,
        end_ts=end_ms,
        depth_levels=settings.depth_levels,
        fees_bps=float(fees_bps),
        fill_model=FillModel(fill_model),
        market_fill=MarketFillModel(market_fill),
        slippage_bps=float(slippage_bps),
        bar_interval_ms=parse_tf_to_ms(bar_interval),
        deterministic=True,
        seed=42,
        max_leverage=float(max_leverage),
    )

    engine = MarketReplayEngine(
        config=config,
        trades=iter_trade_events(settings, symbol, start_ms, end_ms),
        snapshots=(
            iter_snapshot_events(settings, symbol, start_ms, end_ms)
            if include_snapshots
            else iter(())
        ),
        stats=stats,
        strategy=strategy,
    )
    replay_result = engine.run()

    run_id = f"{strategy_name}-{_ts(datetime.now(timezone.utc))}"
    output = {
        "run_id": run_id,
        "strategy_name": strategy_name,
        "symbol": symbol,
        "start": start,
        "end": end,
        "bar_interval": bar_interval,
        "fees_bps": fees_bps,
        "max_leverage": float(max_leverage),
        "include_snapshots": bool(include_snapshots),
        "metrics": replay_result.metrics,
        "events_processed": replay_result.events_processed,
        "equity": replay_result.equity,
        "trades": replay_result.trades,
        "positions": replay_result.positions,
        "blotter": replay_result.blotter,
        "strategy_params": strategy_params,
    }

    run_output_dir.mkdir(parents=True, exist_ok=True)
    out_file = run_output_dir / f"{strategy_name}_result.json"
    out_file.write_text(json.dumps(output, indent=2), encoding="utf-8")

    return ReplayRun(
        strategy_name=strategy_name,
        run_id=run_id,
        result=output,
        output_path=out_file,
    )
