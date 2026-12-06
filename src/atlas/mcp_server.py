"""Atlas MCP server (stdio).

Exposes map, brief, find, peek, delta, recent, dupes, dirs, places, and status
to any MCP client. Tool names are unprefixed because the client already
namespaces them by server (`mcp_atlas_map`, `mcp_atlas_find`, ...).
"""

from __future__ import annotations

from pathlib import Path

from . import brief as briefmod
from . import config as cfgmod
from . import db as dbmod
from . import delta as deltamod
from . import dirs as dirsmod
from . import dupes as dupesmod
from . import find as findmod
from . import fresh
from . import grep as grepmod
from . import mapgen
from . import peek as peekmod
from . import projects as projectsmod
from . import recent as recentmod
from . import status as statusmod

from mcp.server.mcpserver import MCPServer

server = MCPServer("atlas")


def _conn():
    return dbmod.ensure(cfgmod.data_path())


@server.tool()
def map(path: str = "", budget: int = 800, depth: int = 4,
        show_bytes: bool = False) -> str:
    """Terrain map of an indexed directory, under a token budget.

    Returns a directory tree with file counts and heat; `show_bytes` adds
    apparent size, plus allocated size when they differ (sparse files).
    Empty path means the home root.
    """
    conn = _conn()
    try:
        return mapgen.build(conn, cfgmod.load(), path or None, budget, depth,
                            show_bytes)
    finally:
        conn.close()


@server.tool()
def find(query: str, limit: int = 20, in_path: str = "", ext: str = "") -> str:
    """Ranked file paths matching a name query.

    Returns paths and confidence, never file contents. `in_path` restricts to a
    subtree; `ext` restricts to an extension.
    """
    conn = _conn()
    try:
        results = findmod.find(conn, query, limit, in_path or None, ext or None)
        text = findmod.format_results(results) or "(no match)"
        if fresh.stale():
            text = fresh.line() + "\n" + text
        return text
    finally:
        conn.close()


@server.tool()
def peek(path: str, lines: int = 15) -> str:
    """Extractive summary of a file before reading it.

    First non-empty line plus headings, capped at ~300 tokens. Secret-like
    paths (.env, keys, credentials) are refused and logged.
    """
    conn = _conn()
    try:
        return peekmod.peek(path, lines, conn=conn, cfg=cfgmod.load(), tool="mcp")
    finally:
        conn.close()


@server.tool()
def delta(cursor: str = "mcp", cap: int = 8) -> str:
    """Filesystem and app changes since this cursor's previous call.

    O(changes), not O(files): returns "(no changes)" when nothing moved.
    """
    conn = _conn()
    try:
        return deltamod.get_delta(conn, cursor, cap) or "(no changes)"
    finally:
        conn.close()


@server.tool()
def brief(path: str = "", budget: int = 450) -> str:
    """One-call project briefing: what it is, where to start, what changed.

    Returns docs, entry points, layout, languages, dependencies, git state and
    recent files, capped at ~450 estimated tokens. Use this first when resuming
    a project instead of reading its README.
    """
    conn = _conn()
    try:
        return briefmod.brief(conn, path or ".", budget, cfgmod.load())
    finally:
        conn.close()


@server.tool()
def recent(in_path: str = "", since_minutes: int = 1440, limit: int = 10) -> str:
    """Newest indexed files first, optionally scoped to a folder or place name."""
    cfg = cfgmod.load()
    conn = _conn()
    try:
        root = None
        if in_path:
            place = cfg.get("places", {}).get(in_path)
            root = (str(Path(place["path"]).expanduser()) if place
                    else str(Path(in_path).expanduser()))
        rows = recentmod.recent(conn, root, since_minutes, limit)
        if not rows:
            return "(nothing recent)"
        home = str(Path.home())
        lines = []
        for r in rows:
            p = f"{r['path']}/{r['name']}"
            if p.startswith(home):
                p = "~" + p[len(home):]
            line = f"{p}  {recentmod.human_size(r['size'])}  {recentmod.age(r['mtime'])}"
            if r.get("summary"):
                line += f"  — {r['summary']}"
            lines.append(line)
        return "\n".join(lines)
    finally:
        conn.close()


@server.tool()
def dupes(min_size: int = 1, max_size: int = 4 << 30, limit: int = 20) -> str:
    """Duplicate files by content: size-first, incremental sha256 cache, hardlink-aware."""
    cfg = cfgmod.load()
    conn = _conn()
    try:
        res = dupesmod.find_dupes(conn, cfg, min_size, max_size, limit)
        return dupesmod.format_dupes(res, limit)
    finally:
        conn.close()


@server.tool()
def dirs(path: str = "", mode: str = "list", stale_days: int = 365,
         limit: int = 30) -> str:
    """Directory hygiene: mode in {'list', 'empty', 'junk', 'stale'}."""
    if mode not in {"list", "empty", "junk", "stale"}:
        return f"(invalid mode: {mode} — expected list, empty, junk, or stale)"
    conn = _conn()
    try:
        target = Path(path).expanduser() if path else Path.home()
        return dirsmod.render(conn, target, mode, stale_days, limit)
    finally:
        conn.close()


@server.tool()
def grep(pattern: str, in_path: str = "", ext: str = "",
         budget: int = 600, limit: int = 40, case_sensitive: bool = False) -> str:
    """Secret-gated, token-budgeted content search over allowed paths or places."""
    conn = _conn()
    try:
        return grepmod.grep(
            conn, cfgmod.load(), pattern,
            in_path=in_path or None, ext=ext or None,
            budget=budget, max_matches=limit,
            case_sensitive=case_sensitive, tool="mcp",
        )
    finally:
        conn.close()


@server.tool()
def projects(in_path: str = "", budget: int = 450, limit: int = 25) -> str:
    """One-call index of detected projects (git repos / manifests) with branch and activity."""
    conn = _conn()
    try:
        return projectsmod.list_projects(conn, cfgmod.load(), in_path or None, budget, limit)
    finally:
        conn.close()


@server.tool()
def places() -> str:
    """Named roots the agent may consult (downloads, documents, projets, ...)."""
    return statusmod.places(cfgmod.load())


@server.tool()
def status() -> str:
    """Index status: files, dirs, last event, roots, summary mode."""
    conn = _conn()
    try:
        return statusmod.status(conn, cfgmod.load())
    finally:
        conn.close()


def run() -> None:
    server.run("stdio")
