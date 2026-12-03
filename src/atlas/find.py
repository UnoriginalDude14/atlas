"""Filename search over the index: FTS5 first, LIKE fallback."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from . import secrets
from .paths import under
from .tokens import est


def _fts_query(q: str) -> str:
    toks = [t for t in re.split(r"\s+", q.strip()) if t]
    return " ".join('"%s"*' % t.replace('"', "") for t in toks)


def find(conn, query: str, limit: int = 20, in_path: str | None = None,
         ext: str | None = None, include_sensitive: bool = False) -> list[dict]:
    q = query.strip()
    if not q:
        return []
    rows = []
    match = _fts_query(q)
    if match:
        try:
            rows = conn.execute(
                """SELECT f.id, f.name, d.path, f.size, f.mtime, f.access_count,
                          f.summary, bm25(files_fts) AS rank
                   FROM files_fts
                   JOIN files f ON f.id = files_fts.rowid
                   JOIN dirs  d ON d.id = f.dir_id
                   WHERE files_fts MATCH ?
                   ORDER BY rank
                   LIMIT 300""",
                (match,),
            ).fetchall()
        except sqlite3.OperationalError:
            rows = []
    if not rows:
        rows = conn.execute(
            """SELECT f.id, f.name, d.path, f.size, f.mtime, f.access_count,
                      f.summary, 1e9 AS rank
               FROM files f JOIN dirs d ON d.id = f.dir_id
               WHERE f.name LIKE ? ORDER BY f.mtime DESC LIMIT 300""",
            (f"%{q}%",),
        ).fetchall()

    prefix = str(Path(in_path).expanduser()) if in_path else None
    want_ext = ext.lower().lstrip(".") if ext else None
    sens: set[str] = set()
    if not include_sensitive:
        try:
            sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
        except sqlite3.Error:
            sens = set()
    out = []
    for r in rows:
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

    out.sort(key=lambda r: (-bonus(r["name"]), r["rank"]))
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
