"""Filename search over the index: FTS5 first, LIKE fallback."""

from __future__ import annotations

import math
import re
import sqlite3
import time
from pathlib import Path

from . import secrets
from .paths import like_escape, like_prefix, under

HALF_LIFE_DAYS = 14.0


def _fts_query(q: str) -> str:
    toks = [t for t in re.split(r"\s+", q.strip()) if t]
    return " ".join('"%s"*' % t.replace('"', "") for t in toks)


def _frecency(access_count: int | None, last_access: int | None, now: float) -> float:
    count = access_count or 0
    if count <= 0:
        return 0.0
    if last_access:
        age_days = max(0.0, (now - float(last_access)) / 86400.0)
        decay = 0.5 ** (age_days / HALF_LIFE_DAYS)
    else:
        decay = 0.5
    return math.log1p(count) * decay


def find(conn, query: str, limit: int = 20, in_path: str | None = None,
         ext: str | None = None, include_sensitive: bool = False) -> list[dict]:
    q = query.strip()
    if not q:
        return []

    prefix = str(Path(in_path).expanduser()) if in_path else None
    if prefix and len(prefix) > 1:
        prefix = prefix.rstrip("/\\")
    want_ext = ext.lower().lstrip(".") if ext else None

    # Push subtree and extension filters into SQL *before* LIMIT so a common
    # filename (index, page, config) is never truncated by global matches
    # outside `in_path`.
    extra_where: list[str] = []
    extra_params: list = []
    if prefix:
        extra_where.append("(d.path = ? OR d.path LIKE ? ESCAPE '\\')")
        extra_params.extend([prefix, like_prefix(prefix)])
    if want_ext:
        extra_where.append("lower(f.name) LIKE ? ESCAPE '\\'")
        extra_params.append("%." + like_escape(want_ext))
    extra_sql = (" AND " + " AND ".join(extra_where)) if extra_where else ""

    rows = []
    match = _fts_query(q)
    if match:
        try:
            rows = conn.execute(
                f"""SELECT f.id, f.name, d.path, f.size, f.mtime,
                           f.access_count, f.last_access, f.summary,
                           bm25(files_fts) AS rank
                    FROM files_fts
                    JOIN files f ON f.id = files_fts.rowid
                    JOIN dirs  d ON d.id = f.dir_id
                    WHERE files_fts MATCH ?{extra_sql}
                    ORDER BY rank
                    LIMIT 300""",
                (match, *extra_params),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    if not rows:
        rows = conn.execute(
            f"""SELECT f.id, f.name, d.path, f.size, f.mtime,
                       f.access_count, f.last_access, f.summary,
                       1e9 AS rank
                FROM files f JOIN dirs d ON d.id = f.dir_id
                WHERE f.name LIKE ?{extra_sql}
                ORDER BY f.mtime DESC
                LIMIT 300""",
            (f"%{q}%", *extra_params),
        ).fetchall()

    sens: set[str] = set()
    if not include_sensitive:
        try:
            sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
        except sqlite3.Error:
            sens = set()
    out = []
    for r in rows:
        # Keep exact-case subtree check in Python because SQLite LIKE is
        # case-insensitive for ASCII (e.g. cally/Ai vs cally/AI).
        if prefix and not (str(r["path"]) == prefix
                           or str(r["path"]).startswith(under(prefix))):
            continue
        if want_ext and not r["name"].lower().endswith("." + want_ext):
            continue
        full = f"{r['path']}/{r['name']}"
        if not include_sensitive and (full in sens or secrets.classify(full)):
            continue
        out.append(dict(r))

    ql = q.lower()
    now = time.time()

    def bonus(name: str) -> int:
        n = name.lower()
        stem = n[: n.rfind(".")] if "." in n else n
        if n == ql:
            return 3
        if stem == ql:
            return 2
        if stem.startswith(ql):
            return 1
        return 0

    def sort_key(r: dict):
        frec = _frecency(r.get("access_count"), r.get("last_access"), now)
        # bm25() is negative (more negative = stronger match); subtract a
        # bounded frecency bonus so frequently peeked files rise among peers
        # without overriding an exact filename match.
        return (-bonus(r["name"]), r["rank"] - 0.5 * frec, -frec)

    out.sort(key=sort_key)
    out = out[:limit]
    for i, r in enumerate(out):
        r["confidence"] = min(0.99, 0.70 + 0.10 * bonus(r["name"]) - 0.01 * i)
    return out


def format_results(results: list[dict], explain: bool = True) -> str:
    if not results:
        return ""
    lines = []
    home = str(Path.home())
    for r in results:
        p = f"{r['path']}/{r['name']}"
        if p.startswith(home):
            p = "~" + p[len(home):]
        line = f"{p}  {int(r['confidence'] * 100)}%"
        if explain and r.get("summary"):
            line += f"  — {r['summary']}"
        lines.append(line)
    return "\n".join(lines)
