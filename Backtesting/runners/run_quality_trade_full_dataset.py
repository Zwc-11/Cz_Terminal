from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from Backtesting.quality_full_dataset.runner import main
from Backtesting.quality_full_dataset.shared import PAPER_ENTRY_METHOD_LIBRARY

__all__ = ["PAPER_ENTRY_METHOD_LIBRARY", "main"]


if __name__ == "__main__":
    main()
