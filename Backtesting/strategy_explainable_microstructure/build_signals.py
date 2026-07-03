from __future__ import annotations

from pathlib import Path
import sys

BACKTESTING_ROOT = Path(__file__).resolve().parents[1]
if str(BACKTESTING_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKTESTING_ROOT))

from strategies.explainable_microstructure.build_signals import SignalBuildResult, build_signals

__all__ = ["SignalBuildResult", "build_signals"]
