"""Stat-only reconcile: the burst that replaces the always-on watcher.

Walk the configured roots, compare size+mtime against the index, apply the diff
(insert/update/delete), journal the changes as events so `delta` keeps working,
and refresh the rollups of the directories actually touched.

No git FTS rebuild, no full rollup: a few seconds on 60k files, zero when idle.
"""

from __future__ import annotations

import fcntl
import json
import os
import stat
import time
from pathlib import Path

try:  # Windows has no resource module; health degrades to wall time only
    import resource
except ImportError:  # pragma: no cover
    resource = None

from . import config as cfgmod
from . import health as healthmod
from .indexer import _alloc, ensure_dir, iter_files
from .paths import like_prefix, under as under_path


def _acquire_lock():
    """One burst at a time: timer, manual run and `recent --fresh` must not race."""
    p = Path(str(cfgmod.data_path()) + ".reconcile.lock")
    fh = open(p, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return fh


def _write_health(seconds: float, cpu_seconds: float, result: dict) -> None:
    healthmod.record(seconds, cpu_seconds, result)


def _doc_name(name: str) -> bool:
    low = name.lower()
    return low.startswith(("readme", "index")) or low.endswith(".md")


def reconcile(conn, cfg: dict, roots: list[Path] | None = None) -> dict:
    lock = _acquire_lock()
    if lock is None:
        return {"skipped": "another reconcile is running", "walked": 0,
                "added": 0, "changed": 0, "deleted": 0, "seconds": 0.0}
    t0 = time.perf_counter()
    cpu0 = time.process_time()
    roots = [Path(r).expanduser() for r in (roots or cfgmod.roots(cfg))]
    prefixes = [under_path(str(r)) for r in roots]

    def under(p: str) -> bool:
        return any(p == pre[:-1] or p.startswith(pre) for pre in prefixes)

    seen: dict[str, tuple[int, int, int]] = {}
    for root in roots:
        for p in iter_files(root, cfg):
            try:
                st = p.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            seen[str(p)] = (st.st_size, int(st.st_mtime), st.st_mtime_ns, _alloc(st))

    # Only load rows inside the walked roots: a scoped burst must not hold the
    # whole corpus in memory (millions of rows on a big machine).
    scope, sparams = "", []
    if roots:
        scope = " WHERE " + " OR ".join(
            "(d.path = ? OR d.path LIKE ? ESCAPE '\\')" for _ in roots
        )
        for r in roots:
            sparams += [str(r), like_prefix(str(r))]

    # Only the roots' own dirs: ensure_dir() creates/fetches the ancestors it
    # needs, so a scoped burst never loads 16k dirs.
    dir_cache: dict[str, int] = {}
    for r in roots:
        for row in conn.execute(
            "SELECT id, path FROM dirs WHERE path = ? OR path LIKE ? ESCAPE '\\'",
            (str(r), like_prefix(str(r))),
        ):
            dir_cache[row["path"]] = row["id"]
    db: dict[str, tuple[int, int, int, int, int | None]] = {}
    for r in conn.execute(
        "SELECT f.id, f.dir_id, f.size, f.mtime, f.mtime_ns, f.alloc_bytes, "
        "f.name, d.path "
        "FROM files f JOIN dirs d ON d.id = f.dir_id" + scope,
        sparams,
    ):
        db[os.path.join(r["path"], r["name"])] = (
            r["id"], r["dir_id"], r["size"], r["mtime"], r["mtime_ns"],
            r["alloc_bytes"],
        )

    added = [p for p in seen if p not in db]
    changed: list[str] = []
    backfill: list[tuple[int, int]] = []  # rows indexed before mtime_ns existed
    alloc_fix: list[tuple[int, int]] = []  # rows indexed before alloc_bytes existed
    for p, (size, mtime, ns, alloc) in seen.items():
        row = db.get(p)
        if row is None:
            continue
        _, _, cur_size, cur_mtime, cur_ns, cur_alloc = row
        if cur_size != size:
            changed.append(p)
        elif cur_ns is not None and cur_ns != ns:
            changed.append(p)
        elif cur_ns is None and cur_mtime != mtime:
            changed.append(p)
        else:
            if cur_ns is None:
                backfill.append((ns, row[0]))
            if cur_alloc is None or cur_alloc != alloc:
                alloc_fix.append((alloc, row[0]))
    deleted = [p for p in db if p not in seen and under(p)]

    now = int(time.time())
    events: list[tuple] = []
    touched: set[int] = set()

    for p in added:
        f = Path(p)
        did = ensure_dir(conn, f.parent, dir_cache)
        ext = f.suffix.lower().lstrip(".") or None
        size, mtime, ns, alloc = seen[p]
        row = conn.execute(
            "INSERT INTO files(dir_id, name, ext, size, mtime, mtime_ns, alloc_bytes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) RETURNING id",
            (did, f.name, ext, size, mtime, ns, alloc),
        ).fetchone()
        conn.execute(
            "INSERT INTO files_fts(rowid, name, path) VALUES (?, ?, ?)",
            (row[0], f.name, p),
        )
        events.append((now, "fs", "create", p, size, mtime))
        touched.add(did)
        if _doc_name(f.name):
            conn.execute("UPDATE dirs SET summary = NULL WHERE id = ?", (did,))

    for p in changed:
        fid, did, _, _, _, _ = db[p]
        size, mtime, ns, alloc = seen[p]
        conn.execute(
            "UPDATE files SET size = ?, mtime = ?, mtime_ns = ?, alloc_bytes = ?, "
            "summary = NULL, summary_hash = NULL, content_hash = NULL WHERE id = ?",
            (size, mtime, ns, alloc, fid),
        )
        events.append((now, "fs", "write", p, size, mtime))
        touched.add(did)
        if _doc_name(Path(p).name):
            conn.execute("UPDATE dirs SET summary = NULL WHERE id = ?", (did,))

    for p in deleted:
        fid, did, _, _, _, _ = db[p]
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (fid,))
        conn.execute("DELETE FROM files WHERE id = ?", (fid,))
        events.append((now, "fs", "delete", p, None, None))
        touched.add(did)
        if _doc_name(Path(p).name):
            conn.execute("UPDATE dirs SET summary = NULL WHERE id = ?", (did,))

    if backfill:
        # Legacy rows (no mtime_ns) cannot prove the content did not change in
        # the same second: drop their derived summaries once.
        conn.executemany(
            "UPDATE files SET mtime_ns = ?, summary = NULL, summary_hash = NULL, "
            "content_hash = NULL WHERE id = ?", backfill)
    if alloc_fix:
        conn.executemany("UPDATE files SET alloc_bytes = ? WHERE id = ?", alloc_fix)
    if events:
        conn.executemany(
            "INSERT INTO events(ts, source, op, path, size, mtime) VALUES (?, ?, ?, ?, ?, ?)",
            events,
        )
    for did in touched:
        conn.execute(
            """UPDATE dirs SET
                 file_count   = (SELECT COUNT(*) FROM files WHERE dir_id = dirs.id),
                 total_bytes  = (SELECT COALESCE(SUM(size), 0) FROM files WHERE dir_id = dirs.id),
                 newest_mtime = (SELECT MAX(mtime) FROM files WHERE dir_id = dirs.id)
               WHERE id = ?""",
            (did,),
        )
    conn.commit()
    result = {
        "walked": len(seen), "added": len(added), "changed": len(changed),
        "deleted": len(deleted), "seconds": round(time.perf_counter() - t0, 2),
    }
    _write_health(time.perf_counter() - t0, time.process_time() - cpu0, result)
    lock.close()
    return result
