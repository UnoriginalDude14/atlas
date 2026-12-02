"""Access log for sensitive paths: who asked, when, and what happened."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path


def log(conn, tool: str, action: str, path: Path | str,
        rule: str | None = None, detail: str | None = None) -> None:
    try:
        conn.execute(
            "INSERT INTO audit(ts, tool, action, path, rule, detail) VALUES (?,?,?,?,?,?)",
            (int(time.time()), tool, action, str(path), rule, detail),
        )
        conn.commit()
    except sqlite3.Error:
        pass


def _short(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


def tail(conn, limit: int = 25) -> str:
    rows = conn.execute(
        "SELECT ts, tool, action, path, rule FROM audit ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    if not rows:
        return "(no accesses logged)"
    lines = []
    for r in reversed(rows):
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(r["ts"]))
        flag = "REFUSED" if r["action"] == "refused" else r["action"].upper()
        rule = f"  ({r['rule']})" if r["rule"] else ""
        lines.append(f"{when}  {r['tool']:5}  {flag:7}  {_short(r['path'])}{rule}")
    return "\n".join(lines)
