from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
from threading import Lock

from bmxbt.config import load_settings


def _find_repo_root() -> Path:
    for candidate in (Path(__file__).resolve(), *Path(__file__).resolve().parents):
        if (candidate / "sql").is_dir() and (candidate / "shared").is_dir():
            return candidate
    raise RuntimeError("Unable to locate repository root for trading memory schema files.")


class TradingMemoryStore:
    _init_lock = Lock()
    _initialized_paths: set[str] = set()

    def __init__(self, db_path: Path | None = None) -> None:
        settings = load_settings()
        self.db_path = Path(db_path or settings.journal_db_path)
        self.repo_root = _find_repo_root()

    def initialize(self) -> Path:
        db_key = str(self.db_path.resolve())
        with self._init_lock:
            if db_key in self._initialized_paths and self.db_path.exists():
                return self.db_path

            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            schema = (self.repo_root / "sql" / "trading_memory_schema.sql").read_text(
                encoding="utf-8"
            )
            views = (self.repo_root / "sql" / "trading_memory_views.sql").read_text(
                encoding="utf-8"
            )
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.executescript(schema)
                self._apply_migrations(conn)
                conn.executescript(views)
            self._initialized_paths.add(db_key)
        return self.db_path

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        journal_columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(journal_entries)").fetchall()
        }
        if "stop_price" not in journal_columns:
            conn.execute("ALTER TABLE journal_entries ADD COLUMN stop_price REAL")
        if "target_price" not in journal_columns:
            conn.execute("ALTER TABLE journal_entries ADD COLUMN target_price REAL")

    @contextmanager
    def connection(self) -> sqlite3.Connection:
        self.initialize()
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
