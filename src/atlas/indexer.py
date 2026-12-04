"""Filesystem walker and indexer.

Git repositories are indexed through `git ls-files -co --exclude-standard`, so
the repo's own ignore rules do the filtering. Everything else is walked with
Atlas' exclude list.
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Iterable

from . import config as cfgmod
from . import health as healthmod
from .db import connect


def _git_files(dirpath: Path) -> list[str] | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(dirpath), "ls-files", "-co", "--exclude-standard", "-z"],
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return [x for x in out.stdout.decode("utf-8", "replace").split("\0") if x]


def iter_files(root: Path, cfg: dict) -> Iterable[Path]:
    root = Path(root)
    excluded, denied = cfgmod.filters(cfg)
    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dp = Path(dirpath)
        if ".git" in dirnames or (dp / ".git").exists():
            files = _git_files(dp)
            if files is not None:
                for rel in files:
                    p = dp / rel
                    if p.is_symlink() or not p.exists():
                        continue
                    # git ls-files bypasses os.walk: apply the same gates here,
                    # or a tracked .env walks straight into the index.
                    if denied(p) or excluded(p):
                        continue
                    yield p
                dirnames[:] = []
                continue
        keep = []
        for d in dirnames:
            p = dp / d
            if p.is_symlink():
                continue
            if denied(p) or excluded(p):
                continue
            keep.append(d)
        dirnames[:] = keep
        for f in filenames:
            p = dp / f
            if p.is_symlink():
                continue
            if denied(p) or excluded(p):
                continue
            yield p


def ensure_dir(conn, path: Path, cache: dict[str, int]) -> int:
    s = str(path)
    if s in cache:
        return cache[s]
    chain = []
    p = path
    while str(p) not in cache and p != p.parent:
        chain.append(p)
        p = p.parent
    parent_id = cache.get(str(p))
    for d in reversed(chain):
        name = d.name or str(d)
        row = conn.execute(
            """INSERT INTO dirs(path, name, depth, parent_id) VALUES (?, ?, ?, ?)
               ON CONFLICT(path) DO UPDATE SET name = excluded.name
               RETURNING id""",
            (str(d), name, len(d.parts), parent_id),
        ).fetchone()
        parent_id = row[0]
        cache[str(d)] = parent_id
    return cache[s]


def _doc_name(name: str) -> bool:
    low = name.lower()
    return low.startswith(("readme", "index")) or low.endswith(".md")


def _alloc(st) -> int:
    """Allocated bytes; 0 is a valid value for a fully sparse file."""
    blocks = getattr(st, "st_blocks", None)
    return blocks * 512 if blocks is not None else st.st_size


def _flush(conn, batch: list[tuple]) -> None:
    stale_dirs = set()
    for row in batch:
        if not _doc_name(row[1]):
            continue
        cur = conn.execute(
            "SELECT size, mtime_ns FROM files WHERE dir_id = ? AND name = ?",
            (row[0], row[1]),
        ).fetchone()
        if cur is None or cur["size"] != row[3] or (
            cur["mtime_ns"] is not None and cur["mtime_ns"] != row[5]
        ):
            stale_dirs.add(row[0])
    conn.executemany(
        """INSERT INTO files(dir_id, name, ext, size, mtime, mtime_ns, alloc_bytes)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(dir_id, name) DO UPDATE SET
             ext = excluded.ext, size = excluded.size, mtime = excluded.mtime,
             mtime_ns = excluded.mtime_ns, alloc_bytes = excluded.alloc_bytes,
             -- keep the summary when the content did not change; a re-index
             -- must not wipe 6k summaries just because it touched every row.
             summary = CASE WHEN files.size = excluded.size AND (
                 (files.mtime_ns IS NOT NULL AND excluded.mtime_ns IS NOT NULL
                  AND files.mtime_ns = excluded.mtime_ns)
                 OR (files.mtime_ns IS NULL AND files.mtime = excluded.mtime)
               ) THEN files.summary ELSE NULL END,
             content_hash = CASE WHEN files.size = excluded.size AND (
                 (files.mtime_ns IS NOT NULL AND excluded.mtime_ns IS NOT NULL
                  AND files.mtime_ns = excluded.mtime_ns)
                 OR (files.mtime_ns IS NULL AND files.mtime = excluded.mtime)
               ) THEN files.content_hash ELSE NULL END,
             summary_hash = CASE WHEN files.size = excluded.size AND (
                 (files.mtime_ns IS NOT NULL AND excluded.mtime_ns IS NOT NULL
                  AND files.mtime_ns = excluded.mtime_ns)
                 OR (files.mtime_ns IS NULL AND files.mtime = excluded.mtime)
               ) THEN files.summary_hash ELSE NULL END""",
        batch,
    )
    # A changed README/INDEX/.md makes the directory summary stale; an
    # unchanged re-index must not throw the summaries away.
    for did in stale_dirs:
        conn.execute("UPDATE dirs SET summary = NULL WHERE id = ?", (did,))


def rebuild_fts(conn) -> None:
    conn.execute("DELETE FROM files_fts")
    conn.execute(
        """INSERT INTO files_fts(rowid, name, path)
           SELECT f.id, f.name, d.path || ? || f.name
           FROM files f JOIN dirs d ON d.id = f.dir_id""",
        (os.sep,),
    )


def rollup(conn) -> None:
    conn.execute(
        """UPDATE dirs SET
             file_count   = (SELECT COUNT(*) FROM files WHERE dir_id = dirs.id),
             total_bytes  = (SELECT COALESCE(SUM(size), 0) FROM files WHERE dir_id = dirs.id),
             newest_mtime = (SELECT MAX(mtime) FROM files WHERE dir_id = dirs.id)"""
    )


def index(conn, cfg: dict, roots: list[Path] | None = None, quiet: bool = False,
          rebuild: bool = False, db_path: Path | None = None) -> dict:
    """Index, pausing the watcher so its own churn never lands in the journal.

    Changes made during the walk are buffered by the watcher and applied to the
    index after the pause, without emitting events.
    """
    pause = None
    if db_path is not None:
        pause = Path(db_path).parent / "watch.pause"
        try:
            pause.write_text(str(int(time.time())))
        except OSError:
            pause = None
    try:
        return _index(conn, cfg, roots, quiet, rebuild)
    finally:
        if pause is not None:
            try:
                pause.unlink()
            except FileNotFoundError:
                pass


def _index(conn, cfg: dict, roots: list[Path] | None = None, quiet: bool = False,
           rebuild: bool = False) -> dict:
    t0 = time.perf_counter()
    cpu0 = time.process_time()
    if rebuild:
        conn.execute("DELETE FROM files")
        conn.execute("DELETE FROM dirs")
        conn.execute("DELETE FROM files_fts")
        conn.commit()
    roots = roots or cfgmod.roots(cfg)
    cache: dict[str, int] = {}
    batch: list[tuple] = []
    total = 0
    for root in roots:
        for p in iter_files(root, cfg):
            try:
                st = p.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            dir_id = ensure_dir(conn, p.parent, cache)
            ext = p.suffix.lower().lstrip(".") or None
            batch.append((dir_id, p.name, ext, st.st_size, int(st.st_mtime),
                          st.st_mtime_ns, _alloc(st)))
            total += 1
            if len(batch) >= 1000:
                _flush(conn, batch)
                batch.clear()
                conn.commit()
                if not quiet and total % 10000 == 0:
                    print(f"  indexed {total:,} files…")
        if batch:
            _flush(conn, batch)
            batch.clear()
        conn.commit()
    rollup(conn)
    rebuild_fts(conn)
    conn.commit()
    if rebuild:
        conn.execute("VACUUM")
        conn.commit()
    result = {"files": total,
              "dirs": conn.execute("SELECT COUNT(*) FROM dirs").fetchone()[0]}
    healthmod.record(time.perf_counter() - t0, time.process_time() - cpu0,
                     {"walked": total, "changed": 0})
    return result
