"""Extractive peek: a cheap summary of a file before reading it."""

from __future__ import annotations

import ast
import os
import re
import sqlite3
import time
from pathlib import Path

from . import audit
from . import config as cfgmod
from . import secrets
from . import summarize as summod
from .tokens import est

MAX_TOKENS = 300


_CODE_RX: dict[str, list[re.Pattern[str]]] = {
    "ts": [
        re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)"),
        re.compile(r"^\s*export\s+(?:const|let)\s+([A-Za-z_$][\w$]*)\s*="),
    ],
    "rs": [
        re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait|impl)\s+([A-Za-z_][\w:<>,\s]*)"),
    ],
    "go": [
        re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*\s*\([^)]*\))"),
        re.compile(r"^\s*type\s+([A-Za-z_]\w*)\s+(?:struct|interface)"),
    ],
    "c": [
        re.compile(r"^\s*(?:public|private|protected|internal|static|virtual|override|\s)*(?:class|struct|interface|record|enum)\s+([A-Za-z_]\w*)"),
    ],
}
_EXT_GROUP = {
    "ts": "ts", "tsx": "ts", "js": "ts", "jsx": "ts", "mjs": "ts", "cjs": "ts",
    "rs": "rs", "go": "go", "cs": "c", "java": "c", "php": "c",
    "cpp": "c", "cc": "c", "hpp": "c", "h": "c",
}


def _code_outline(path: Path, text: str, limit: int = 24) -> list[str]:
    """Extract a compact line-numbered symbol skeleton for code files."""
    ext = path.suffix.lower().lstrip(".")
    if ext == "py":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            items: list[str] = []
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    items.append(f"L{node.lineno} class {node.name}")
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            prefix = "async def" if isinstance(child, ast.AsyncFunctionDef) else "def"
                            items.append(f"L{child.lineno}   {prefix} {child.name}()")
                            if len(items) >= limit:
                                return items
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
                    args = [a.arg for a in node.args.args[:4]]
                    sig = ", ".join(args) + (", …" if len(node.args.args) > 4 else "")
                    items.append(f"L{node.lineno} {prefix} {node.name}({sig})")
                if len(items) >= limit:
                    break
            return items
        return []

    group = _EXT_GROUP.get(ext)
    if not group:
        return []
    patterns = _CODE_RX[group]
    items = []
    for idx, line in enumerate(text.splitlines(), 1):
        for rx in patterns:
            if rx.match(line):
                cleaned = re.sub(r"\s+", " ", line.strip())
                items.append(f"L{idx} {cleaned[:80]}")
                break
        if len(items) >= limit:
            break
    return items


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
    ext = p.suffix.lower().lstrip(".")
    outline = _code_outline(p, text) if ext != "md" else []
    headings = ([l.strip() for l in all_lines if l.lstrip().startswith("#")][:8]
                if ext in ("md", "mdx", "rst", "txt", "") else [])
    home = str(Path.home())
    shown = str(p)
    if shown.startswith(home):
        shown = "~" + shown[len(home):]
    body = "\n".join(all_lines[:lines])
    out = f"{shown} · {len(all_lines)} lines\n"
    if outline:
        out += (first + "\n") if first and not first.startswith(("import ", "from ")) else ""
        out += "\n".join(outline)
    elif headings:
        out += (first + "\n") if first and first != headings[0] else ""
        out += "\n".join(headings)
    else:
        out += (first + "\n") if first else ""
        out += body
    while est(out) > MAX_TOKENS and len(out) > 40:
        out = out[: int(len(out) * 0.9)].rstrip() + " …"
    return out
