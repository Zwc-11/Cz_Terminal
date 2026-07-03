from __future__ import annotations

import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "py" / "src"))

from bmxbt.io.binance_um_sync import main


if __name__ == "__main__":
    raise SystemExit(main())
