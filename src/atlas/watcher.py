"""Watcher daemon: kernel events -> filtered, coalesced journal + live index.

`atlas watch` runs in the foreground. A flusher thread drains the coalescer
every 2 s and applies the changes to the files table and FTS.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from pathlib import Path

from . import config as cfgmod
from . import db as dbmod
from . import indexer


class _Handler:
    pass


def _make_handler(cfg, pending, lock, db_dir: str | None = None):
    from watchdog.events import FileSystemEventHandler

    class Handler(FileSystemEventHandler):
        def on_any_event(self, event):
            if event.is_directory:
                return
            try:
                p = Path(event.src_path)
            except (TypeError, ValueError):
                return
            if db_dir and str(p.resolve()).startswith(db_dir + os.sep):
                return  # never journal the index's own WAL churn
            if cfgmod.is_denied(cfg, p) or cfgmod.is_excluded(cfg, p):
                return
            dest = getattr(event, "dest_path", None)
            with lock:
                pending[str(p)] = (event.event_type, str(dest) if dest else None)

    return Handler()


def _flush_loop(db_path: Path, pending: dict, lock: threading.Lock):
    conn = dbmod.connect(db_path)
    cache: dict[str, int] = {}
    pause = Path(db_path).parent / "watch.pause"
    paused: dict = {}
    while True:
        time.sleep(2)
        with lock:
            items = list(pending.items())
            pending.clear()
        if pause.exists():
            try:
                age = time.time() - pause.stat().st_mtime
            except OSError:
                age = 0
            if age <= 600:  # an index is running: buffer, never journal
                for k, v in items:
                    paused[k] = v
                continue
            try:
                pause.unlink()  # stale pause left by a crashed indexer
            except OSError:
                pass
        if paused:
            replay(conn, paused, cache)
        if not items:
            continue
        now = int(time.time())
        for path, (etype, dest) in items:
            op = {"created": "create", "modified": "write", "deleted": "delete",
                  "moved": "move"}.get(etype, "write")
            p = Path(path)
            try:
                if op == "delete":
                    if p.exists():      # stale delete: the file came back
                        continue
                    _drop(conn, p)
                elif op == "move" and dest:
                    _drop(conn, p)
                    _upsert(conn, Path(dest), cache)
                else:
                    if not _really_changed(conn, p):
                        continue        # atime/chmod only, no terrain change
                    _upsert(conn, p, cache)
                conn.execute(
                    "INSERT INTO events(ts, source, op, path) VALUES (?, 'fs', ?, ?)",
                    (now, op, path),
                )
            except (OSError, sqlite3.Error):
                continue
        conn.commit()


def _really_changed(conn, p: Path) -> bool:
    """True when size or mtime differs from the index (filters IN_ATTRIB)."""
    try:
        st = p.stat()
    except OSError:
        return False
    row = _row(conn, p)
    if row is None:
        return True
    cur = conn.execute(
        "SELECT size, mtime, mtime_ns FROM files WHERE id = ?", (row[0],)
    ).fetchone()
    if cur is None or cur["size"] != st.st_size:
        return True
    if cur["mtime_ns"] is not None:
        return cur["mtime_ns"] != st.st_mtime_ns
    return cur["mtime"] != int(st.st_mtime)


def replay(conn, paused: dict, cache: dict) -> None:
    """Apply paths buffered during an index pause, without emitting events."""
    for path, (etype, dest) in list(paused.items()):
        try:
            if etype == "deleted":
                _drop(conn, Path(path))
            elif etype == "moved" and dest:
                _drop(conn, Path(path))
                _upsert(conn, Path(dest), cache)
            else:
                _upsert(conn, Path(path), cache)
        except (OSError, sqlite3.Error):
            continue
    paused.clear()
    conn.commit()


def _row(conn, p: Path):
    return conn.execute(
        "SELECT f.id FROM files f JOIN dirs d ON d.id = f.dir_id "
        "WHERE d.path = ? AND f.name = ?",
        (str(p.parent), p.name),
    ).fetchone()


def _drop(conn, p: Path) -> None:
    row = _row(conn, p)
    if row:
        conn.execute("DELETE FROM files WHERE id = ?", (row[0],))
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (row[0],))
        _touch_dir(conn, p.parent)


def _touch_dir(conn, parent: Path) -> None:
    conn.execute(
        """UPDATE dirs SET
             file_count   = (SELECT COUNT(*) FROM files WHERE dir_id = dirs.id),
             total_bytes  = (SELECT COALESCE(SUM(size), 0) FROM files WHERE dir_id = dirs.id),
             newest_mtime = (SELECT MAX(mtime) FROM files WHERE dir_id = dirs.id)
           WHERE path = ?""",
        (str(parent),),
    )


def _upsert(conn, p: Path, cache: dict) -> None:
    if not p.is_file():
        return
    st = p.stat()
    did = indexer.ensure_dir(conn, p.parent, cache)
    conn.execute(
        """INSERT INTO files(dir_id, name, ext, size, mtime, mtime_ns, alloc_bytes)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(dir_id, name) DO UPDATE SET
             ext = excluded.ext, size = excluded.size, mtime = excluded.mtime,
             mtime_ns = excluded.mtime_ns, alloc_bytes = excluded.alloc_bytes,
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
        (did, p.name, p.suffix.lower().lstrip(".") or None, st.st_size,
         int(st.st_mtime), st.st_mtime_ns, indexer._alloc(st)),
    )
    if indexer._doc_name(p.name):
        conn.execute("UPDATE dirs SET summary = NULL WHERE id = ?", (did,))
    row = conn.execute(
        "SELECT id FROM files WHERE dir_id = ? AND name = ?", (did, p.name)
    ).fetchone()
    if row:
        conn.execute("DELETE FROM files_fts WHERE rowid = ?", (row[0],))
        conn.execute(
            "INSERT INTO files_fts(rowid, name, path) VALUES (?, ?, ?)",
            (row[0], p.name, str(p)),
        )
    _touch_dir(conn, p.parent)


def watch_roots(cfg: dict) -> list[Path]:
    """Subtrees the daemon watches: `[watch].include`, else places + ~/cally.

    Watching the whole home is not viable: app logs and stores (Discord,
    Electron, gateway) write continuously and saturate inotify.
    """
    inc = cfg.get("watch", {}).get("include") or []
    if inc:
        roots = [Path(p).expanduser() for p in inc]
    else:
        roots = [Path(v["path"]).expanduser() for v in cfg.get("places", {}).values()]
        work = Path.home() / "cally"
        if work.is_dir():
            roots.append(work)
    seen, out = set(), []
    for r in roots:
        if r.is_dir() and str(r) not in seen:
            seen.add(str(r))
            out.append(r)
    return out


def run(cfg: dict, db_path: Path) -> None:
    from watchdog.observers import Observer

    dbmod.ensure(db_path)
    pending: dict = {}
    lock = threading.Lock()
    threading.Thread(target=_flush_loop, args=(db_path, pending, lock), daemon=True).start()

    obs = Observer()
    handler = _make_handler(cfg, pending, lock, str(db_path.parent.resolve()))
    for root in watch_roots(cfg):
        try:
            obs.schedule(handler, str(root), recursive=True)
            print(f"watching {root}")
        except OSError as e:
            print(f"cannot watch {root}: {e}")
            print("on Linux, raise the limit: fs.inotify.max_user_watches = 524288")
    obs.start()
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        obs.stop()
    obs.join()
