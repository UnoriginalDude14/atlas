"""Newest files first — the "I just downloaded something" query."""

from __future__ import annotations

import time
from pathlib import Path


from .paths import like_prefix

def recent(conn, root: str | None = None, since_minutes: int = 1440,
           limit: int = 10) -> list[dict]:
    since = int(time.time()) - max(0, since_minutes) * 60
    where = "f.mtime >= ?"
    params: list = [since]
    if root:
        where += " AND (d.path = ? OR d.path LIKE ? ESCAPE '\\')"
        params += [root, like_prefix(root)]
    rows = conn.execute(
        f"""SELECT f.name, d.path, f.size, f.mtime, f.summary
            FROM files f JOIN dirs d ON d.id = f.dir_id
            WHERE {where}
            ORDER BY f.mtime DESC, f.name
            LIMIT ?""",
        (*params, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def human_size(n: int | None) -> str:
    if not n:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    v = float(n)
    for u in units:
        if v < 1024 or u == units[-1]:
            return f"{v:.0f} {u}" if u == "B" else f"{v:.1f} {u}"
        v /= 1024
    return f"{n} B"


def age(mtime: int) -> str:
    d = max(0, int(time.time()) - int(mtime))
    if d < 120:
        return f"{d}s ago"
    if d < 7200:
        return f"{d // 60}min ago"
    if d < 172800:
        return f"{d // 3600}h ago"
    return f"{d // 86400}d ago"
