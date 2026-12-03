"""Stat-only reconcile: the burst that replaces the always-on watcher.

Walk the configured roots, compare size+mtime with the index, apply the diff
(insert/update/delete), journal the changes as events so `delta` keeps working,
and refresh the rollups of the directories actually touched.

No git FTS rebuild, no full rollup: a few seconds on 60k files, zero when idle.
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path

from . import config as cfgmod
from .indexer import ensure_dir, iter_files


def reconcile(conn, cfg: dict, roots: list[Path] | None = None) -> dict:
    t0 = time.perf_counter()
    roots = [Path(r).expanduser() for r in (roots or cfgmod.roots(cfg))]
    prefixes = [str(r).rstrip(os.sep) + os.sep for r in roots]

    def under(p: str) -> bool:
        return any(p == pre[:-1] or p.startswith(pre) for pre in prefixes)

    seen: dict[str, tuple[int, int]] = {}
    for root in roots:
        for p in iter_files(root, cfg):
            try:
                st = p.stat()
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            seen[str(p)] = (st.st_size, int(st.st_mtime))

    dir_cache = {r["path"]: r["id"] for r in conn.execute("SELECT id, path FROM dirs")}
    db: dict[str, tuple[int, int, int, int]] = {}
    for r in conn.execute(
        "SELECT f.id, f.dir_id, f.size, f.mtime, f.name, d.path "
        "FROM files f JOIN dirs d ON d.id = f.dir_id"
    ):
        db[os.path.join(r["path"], r["name"])] = (r["id"], r["dir_id"], r["size"], r["mtime"])

    added = [p for p in seen if p not in db]
    changed = [p for p, (s, m) in seen.items()
               if p in db and (db[p][2] != s or db[p][3] != m)]
    deleted = [p for p in db if p not in seen and under(p)]

    now = int(time.time())
    events: list[tuple] = []
    touched: set[int] = set()

    for p in added:
        f = Path(p)
        did = ensure_dir(conn, f.parent, dir_cache)
        ext = f.suffix.lower().lstrip(".") or None
        size, mtime = seen[p]
        row = conn.execute(
            "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, ?, ?, ?, ?) "
            "RETURNING id",
            (did, f.name, ext, size, mtime),
        ).fetchone()
        conn.execute(
            "INSERT INTO files_fts(rowid, name, path) VALUES (?, ?, ?)",
            (row[0], f.name, p),
        )
        events.append((now, "fs", "create", p, size, mtime))
        touched.add(did)

    for p in changed:
        fid, did, _, _ = db[p]
        size, mtime = seen[p]
        conn.execute(
            "UPDATE files SET size = ?, mtime = ?, summary = NULL WHERE id = ?",
            (size, mtime, fid),
        )
        events.append((now, "fs", "write", p, size, mtime))
        touched.add(did)

    for p in deleted:
        fid, did, _, _ = db[p]
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (fid,))
        conn.execute("DELETE FROM files WHERE id = ?", (fid,))
        events.append((now, "fs", "delete", p, None, None))
        touched.add(did)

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
    return {
        "walked": len(seen), "added": len(added), "changed": len(changed),
        "deleted": len(deleted), "seconds": round(time.perf_counter() - t0, 2),
    }
