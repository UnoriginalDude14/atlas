"""Extractive peek: a cheap summary of a file before reading it."""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

from . import audit
from . import config as cfgmod
from . import secrets
from . import summarize as summod
from .tokens import est

MAX_TOKENS = 300


def _has_symlink(p: Path) -> bool:
    return any(q.is_symlink() for q in (p, *p.parents) if q != q.parent)


def read_safe(path: str | Path, cfg: dict | None = None,
              limit: int | None = None,
              sensitive: set[str] | None = None) -> str | None:
    """One gated read primitive: no symlink, no denied path, no secret name.

    Returns None when the file is off-limits or unreadable, so callers cannot
    forget one of the three checks.
    """
    p = Path(path).expanduser()
    if _has_symlink(p):
        return None
    if sensitive is not None and str(p) in sensitive:
        return None
    if cfg is not None:
        _, denied = cfgmod.filters(cfg)
        if denied(p):
            return None
    if secrets.classify(p) is not None:
        return None
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(limit)  # limit is bytes here, decoded below
    return data.decode("utf-8", "replace")


def peek(path: str, lines: int = 15, conn=None, cfg: dict | None = None,
         tool: str = "peek") -> str:
    p = Path(path).expanduser()
    # Never follow a symlink: the name gate sees "notes.md" while the target is
    # ~/.ssh/id_ed25519. Refuse if the file or any parent is a link.
    if _has_symlink(p):
        if conn is not None:
            audit.log(conn, tool, "refused", p, "symlink")
        return f"(refused: {p.name} is (or is inside) a symlink — not followed)"
    rule = secrets.classify(p)
    if rule is None and conn is not None:
        try:
            row = conn.execute("SELECT rule FROM sensitive WHERE path = ?", (str(p),)).fetchone()
        except sqlite3.Error:
            row = None
        if row:
            rule = row["rule"]
    if rule is None and cfg is not None and cfgmod.is_denied(cfg, p):
        rule = "deny-list"
    if rule:
        if conn is not None:
            audit.log(conn, tool, "refused", p, rule)
        return f"(refused: {p.name} matches '{rule}' — secrets are not readable through Atlas)"
    if not p.is_file():
        return f"(not a file: {path})"
    if conn is not None:
        audit.log(conn, tool, "read", p)
    # O_NOFOLLOW closes the TOCTOU window: the pre-check can race, the open
    # cannot follow a link that appeared in between.
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as e:
        return f"(unreadable: {e})"
    with os.fdopen(fd, "r", errors="replace") as fh:
        text = fh.read()
    if conn is not None:
        try:
            now = int(time.time())
            row = conn.execute(
                """SELECT f.id, f.dir_id FROM files f JOIN dirs d ON d.id = f.dir_id
                   WHERE d.path = ? AND f.name = ?""",
                (str(p.parent), p.name),
            ).fetchone()
            if row is not None:
                conn.execute(
                    """UPDATE files
                       SET summary = ?, summary_hash = ?,
                           access_count = COALESCE(access_count, 0) + 1,
                           last_access = ?
                       WHERE id = ?""",
                    (summod.from_text(text), summod.digest(text), now, row["id"]),
                )
                conn.execute(
                    """UPDATE dirs
                       SET access_count = COALESCE(access_count, 0) + 1,
                           last_access = ?
                       WHERE id = ?""",
                    (now, row["dir_id"]),
                )
                conn.commit()
        except sqlite3.Error:
            pass
    all_lines = text.splitlines()
    first = next((l.strip() for l in all_lines if l.strip()), "")
    headings = [l.strip() for l in all_lines if l.lstrip().startswith("#")][:8]
    home = str(Path.home())
    shown = str(p)
    if shown.startswith(home):
        shown = "~" + shown[len(home):]
    body = "\n".join(all_lines[:lines])
    out = f"{shown} · {len(all_lines)} lines\n"
    out += (first + "\n") if first else ""
    out += ("\n".join(headings) if headings else body)
    while est(out) > MAX_TOKENS and len(out) > 40:
        out = out[: int(len(out) * 0.9)].rstrip() + " …"
    return out
