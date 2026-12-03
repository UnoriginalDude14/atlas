"""SQLite access and schema bootstrap."""

from __future__ import annotations

import sqlite3
from importlib.resources import files as pkg_files
from pathlib import Path


def connect(path: Path | str) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def schema_text() -> str:
    return pkg_files("atlas").joinpath("schema.sql").read_text()


def _migrate(conn) -> None:
    """Additive migrations for databases created before the column existed."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
    if "mtime_ns" not in cols:
        conn.execute("ALTER TABLE files ADD COLUMN mtime_ns INTEGER")
        conn.commit()


def init(path: Path | str) -> sqlite3.Connection:
    conn = connect(path)
    conn.executescript(schema_text())
    _migrate(conn)
    conn.commit()
    return conn


def ensure(path: Path | str) -> sqlite3.Connection:
    p = Path(path)
    conn = connect(p)
    conn.executescript(schema_text())  # CREATE IF NOT EXISTS is idempotent
    _migrate(conn)
    conn.commit()
    return conn
