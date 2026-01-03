from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Dict, Optional


def _get_rss_bytes() -> int:
    try:
        import psutil

        return int(psutil.Process().memory_info().rss)
    except Exception:
        return 0


@dataclass
class PerfTracker:
    decode_time_s: float = 0.0
    replay_time_s: float = 0.0
    strategy_time_s: float = 0.0
    sink_time_s: float = 0.0
    queue_drops: int = 0
    queue_full_time_s: float = 0.0
    events_processed: int = 0
    progress_writes: int = 0
    rss_high_water_bytes: int = 0
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: Optional[float] = None

    def mark_decode(self, dt: float) -> None:
        self.decode_time_s += dt

    def mark_replay(self, dt: float) -> None:
        self.replay_time_s += dt

    def mark_strategy(self, dt: float) -> None:
        self.strategy_time_s += dt

    def mark_sink(self, dt: float) -> None:
        self.sink_time_s += dt

    def mark_queue_drop(self) -> None:
        self.queue_drops += 1

    def mark_queue_full_time(self, dt: float) -> None:
        self.queue_full_time_s += dt

    def mark_progress_write(self) -> None:
        self.progress_writes += 1

    def sample_rss(self) -> None:
        rss = _get_rss_bytes()
        if rss > self.rss_high_water_bytes:
            self.rss_high_water_bytes = rss

    def finish(self) -> None:
        self.finished_at = time.perf_counter()

    def to_dict(self) -> Dict[str, object]:
        elapsed = None
        if self.finished_at is not None:
            elapsed = self.finished_at - self.started_at
        return {
            "decode_time_s": round(self.decode_time_s, 6),
            "replay_time_s": round(self.replay_time_s, 6),
            "strategy_time_s": round(self.strategy_time_s, 6),
            "sink_time_s": round(self.sink_time_s, 6),
            "queue_drops": self.queue_drops,
            "queue_full_time_s": round(self.queue_full_time_s, 6),
            "events_processed": self.events_processed,
            "progress_writes": self.progress_writes,
            "rss_high_water_bytes": self.rss_high_water_bytes,
            "elapsed_s": round(elapsed, 6) if elapsed is not None else None,
        }
