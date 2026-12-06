import asyncio
import os
import sys
import time

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from atlas.db import init


def _server(tmp_path):
    db = tmp_path / "a.db"
    cfg = tmp_path / "a.toml"
    tree = tmp_path / "tree"
    proj = tree / "proj"
    proj.mkdir(parents=True)
    (proj / "invoice_mars.pdf").write_bytes(b"pdf-bytes")

    cfg.write_text(
        'version = 1\n[roots]\nt = { path = "%s", mode = "watch" }\n'
        "[exclude]\ndirs = []\nglobs = []\n[deny]\npaths = []\n[places]\n"
        "[map]\nbudget = 800\n" % tree,
        encoding="utf-8",
    )
    conn = init(db)
    now = int(time.time())
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'proj', 1) RETURNING id",
        (str(proj),),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'invoice_mars.pdf', 'pdf', 9, ?)",
        (did, now),
    )
    fid = conn.execute("SELECT id FROM files").fetchone()[0]
    conn.execute(
        "INSERT INTO files_fts(rowid, name, path) VALUES (?, 'invoice_mars.pdf', ?)",
        (fid, str(proj / "invoice_mars.pdf")),
    )
    conn.commit()
    conn.close()
    return db, cfg, proj


def test_mcp_tool_surface_and_calls(tmp_path):
    db, cfg, proj = _server(tmp_path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "atlas", "mcp"],
        env={**os.environ, "ATLAS_DB": str(db), "ATLAS_CONFIG": str(cfg)},
    )

    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                tools = await s.list_tools()
                found = await s.call_tool("find", {"query": "invoice"})
                status = await s.call_tool("status", {})
                rec = await s.call_tool("recent", {})
                dir_out = await s.call_tool("dirs", {"path": str(proj), "mode": "list"})
                dup_out = await s.call_tool("dupes", {})
                return ({t.name for t in tools.tools},
                        found.content[0].text,
                        status.content[0].text,
                        rec.content[0].text,
                        dir_out.content[0].text,
                        dup_out.content[0].text)

    names, found_text, status_text, rec_text, dir_text, dup_text = asyncio.run(go())
    assert {
        "map", "brief", "find", "peek", "delta",
        "recent", "dupes", "dirs", "grep", "projects", "places", "status",
    } <= names
    assert "invoice_mars.pdf" in found_text
    assert "files" in status_text
    assert "invoice_mars.pdf" in rec_text
    assert "proj/" in dir_text
    assert "no duplicates" in dup_text
