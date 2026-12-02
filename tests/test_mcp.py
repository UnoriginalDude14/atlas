import asyncio
import os
import sys

import pytest

pytest.importorskip("mcp")

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from atlas.db import init


def _server(tmp_path):
    db = tmp_path / "a.db"
    cfg = tmp_path / "a.toml"
    cfg.write_text(
        'version = 1\n[roots]\nt = { path = "%s", mode = "watch" }\n'
        "[exclude]\ndirs = []\nglobs = []\n[deny]\npaths = []\n[places]\n"
        "[map]\nbudget = 800\n" % (tmp_path / "tree"),
        encoding="utf-8",
    )
    conn = init(db)
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'proj', 1) RETURNING id",
        (str(tmp_path / "tree" / "proj"),),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'invoice_mars.pdf', 'pdf', 9, 1)",
        (did,),
    )
    fid = conn.execute("SELECT id FROM files").fetchone()[0]
    conn.execute(
        "INSERT INTO files_fts(rowid, name, path) VALUES (?, 'invoice_mars.pdf', ?)",
        (fid, str(tmp_path / "tree" / "proj" / "invoice_mars.pdf")),
    )
    conn.commit()
    conn.close()
    return db, cfg


def test_mcp_tool_surface_and_calls(tmp_path):
    db, cfg = _server(tmp_path)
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
                return ({t.name for t in tools.tools},
                        found.content[0].text,
                        status.content[0].text)

    names, found_text, status_text = asyncio.run(go())
    assert {"map", "find", "peek", "delta", "places", "status"} <= names
    assert "invoice_mars.pdf" in found_text
    assert "files" in status_text
