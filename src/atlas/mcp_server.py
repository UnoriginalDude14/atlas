"""Atlas MCP server (stdio).

Exposes the map, find, peek, delta, places and status tools to any MCP client.
Tool names are unprefixed because the client already namespaces them by server
(`mcp_atlas_map`, `mcp_atlas_find`, ...).
"""

from __future__ import annotations

from . import brief as briefmod
from . import config as cfgmod
from . import db as dbmod
from . import delta as deltamod
from . import fresh
from . import find as findmod
from . import mapgen
from . import peek as peekmod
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
