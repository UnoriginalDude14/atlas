"""Status and places."""

from __future__ import annotations

from pathlib import Path

from . import config as cfgmod


def status(conn, cfg: dict) -> str:
    files = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
    dirs = conn.execute("SELECT COUNT(*) FROM dirs").fetchone()[0]
    ev = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    size = cfgmod.data_path().stat().st_size if cfgmod.data_path().exists() else 0
    roots = ", ".join(str(r) for r in cfgmod.roots(cfg)) or "-"
    return (
        f"db: {cfgmod.data_path()} ({size / 1_048_576:.1f} MB)\n"
        f"index: {files:,} files · {dirs:,} dirs · last event {ev}\n"
        f"roots: {roots}\n"
        f"summaries: {cfg.get('summaries', {}).get('mode', 'extractive')}"
    )


def places(cfg: dict) -> str:
    lines = []
    for name, spec in cfg.get("places", {}).items():
        p = Path(spec["path"]).expanduser()
        mark = "" if p.exists() else "  (missing)"
        lines.append(f"{name} → {spec['path']}{mark}")
    return "\n".join(lines)
