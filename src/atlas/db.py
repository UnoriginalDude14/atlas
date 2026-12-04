"""SQLite access and schema bootstrap."""

from __future__ import annotations

import os
import sqlite3
from importlib.resources import files as pkg_files
from pathlib import Path


def connect(path: Path | str) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    # Filenames leak (client names, "divorce-final.pdf"): keep the database and
    # its WAL private, as SPEC §8 promises.
    for q in (p, Path(str(p) + "-wal"), Path(str(p) + "-shm")):
        if q.exists():
            try:
                os.chmod(q, 0o600)
            except OSError:
                pass
    return conn


def schema_text() -> str:
    return pkg_files("atlas").joinpath("schema.sql").read_text()


def _migrate(conn) -> None:
    """Additive migrations for databases created before the column existed."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
    for col, decl in (("mtime_ns", "INTEGER"), ("alloc_bytes", "INTEGER"),
                      ("summary_hash", "TEXT")):
        if col not in cols:
            conn.execute(f"ALTER TABLE files ADD COLUMN {col} {decl}")
    # Before this column existed, `content_hash` stored a 16-char summary
    # digest. Move those values where they belong; dupes only trusts sha256.
    conn.execute(
        "UPDATE files SET summary_hash = content_hash, content_hash = NULL "
        "WHERE length(content_hash) = 16"
    )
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
