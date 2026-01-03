from __future__ import annotations

import sys

__all__ = ["__version__"]

__version__ = "0.1.0"

if sys.version_info >= (3, 13):
    raise RuntimeError(
        "bmxbt supports Python 3.11/3.12 only. "
        "Python 3.13+ is not supported yet because required native wheels "
        "(pydantic-core/polars) are unavailable. "
        "Please install Python 3.11 or 3.12 and recreate the venv."
    )
