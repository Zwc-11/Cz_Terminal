"""Replay kernel (AUDIT.md Phase 7 / Phase 18 Stage 6).

The strategy-free target-position schedule replay is the hot path the Backtesting
pipeline runs and the first Rust-kernel candidate: no Python callbacks in the loop,
inputs/outputs are struct-of-arrays (the future FFI boundary). A simple-loop
reference and a vectorized kernel are kept side by side and checked for parity to
1e-9, so a Rust implementation can be validated against the same reference before
becoming the default -- with the Python kernel kept as a permanent fallback.
"""

from bmxbt.kernel.schedule_replay import (
    ScheduleReplayResult,
    replay_schedule,
    replay_schedule_reference,
    run_schedule_replay,
)
from bmxbt.kernel.parity import assert_parity

__all__ = [
    "ScheduleReplayResult",
    "replay_schedule",
    "replay_schedule_reference",
    "run_schedule_replay",
    "assert_parity",
]
