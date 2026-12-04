"""Duplicate detection: deterministic, incremental, size-first, hardlink-aware.

Group by size, hash only the collisions, cache the sha256 in
`files.content_hash` (cleared whenever size or mtime changes). Same inode via
two names is a hardlink, not a copy: it counts once and reclaims nothing.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from . import config as cfgmod
from . import secrets
from .peek import _has_symlink

CHUNK = 1 << 20
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def _sha256(p: Path) -> str | None:
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    h = hashlib.sha256()
    try:
        with os.fdopen(fd, "rb") as fh:
            for chunk in iter(lambda: fh.read(CHUNK), b""):
                h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def find_dupes(conn, cfg: dict, min_size: int = 1, max_size: int = 4 << 30,
               limit: int = 20) -> dict:
    _, denied = cfgmod.filters(cfg)
    sensitive = {r[0] for r in conn.execute("SELECT path FROM sensitive")}

    rows = conn.execute(
        """SELECT f.id, f.size, f.content_hash, f.alloc_bytes, f.name, d.path
           FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE f.size >= ? AND f.size <= ?
             AND f.size IN (
               SELECT size FROM files WHERE size >= ? AND size <= ?
               GROUP BY size HAVING COUNT(*) > 1
             )
           ORDER BY f.size DESC""",
        (min_size, max_size, min_size, max_size),
    ).fetchall()

    hashed = 0
    skipped = 0
    groups: dict[tuple[int, str], list[dict]] = {}
    for r in rows:
        p = Path(r["path"]) / r["name"]
        if (str(p) in sensitive or _has_symlink(p)
                or secrets.classify(p) is not None or denied(p)):
            skipped += 1
            continue
        digest = r["content_hash"]
        # Only a real sha256 hex digest is trusted; older rows held a summary
        # digest or garbage.
        if not digest or not SHA256_HEX.match(digest):
            digest = _sha256(p)
            if digest is None:
                skipped += 1
                continue
            conn.execute("UPDATE files SET content_hash = ? WHERE id = ?",
                         (digest, r["id"]))
            hashed += 1
            if hashed % 100 == 0:
                conn.commit()  # a killed run keeps what it already paid for
        groups.setdefault((r["size"], digest), []).append({
            "path": str(p), "name": r["name"], "size": r["size"],
            "alloc": r["alloc_bytes"],
        })

    sets = []
    for (size, digest), files in groups.items():
        # Collapse hardlinks: one inode is one copy, wherever its names live.
        unique: dict[tuple, dict] = {}
        for f in files:
            try:
                st = os.stat(f["path"])
                key = (st.st_dev, st.st_ino)
            except OSError:
                key = ("path", f["path"])
            unique.setdefault(key, f)
        if len(unique) < 2:
            continue
        allocs = sorted(
            (f["alloc"] if f["alloc"] is not None else f["size"])
            for f in unique.values()
        )
        sets.append({
            "size": size, "hash": digest, "files": list(unique.values()),
            "hardlinks": len(files) - len(unique),
            "wasted": sum(allocs[1:]),  # keep one copy; reclaim the rest
        })
    sets.sort(key=lambda g: -g["wasted"])
    wasted = sum(g["wasted"] for g in sets)
    conn.commit()
    return {
        "groups": sets, "wasted": wasted, "hashed": hashed, "skipped": skipped,
        "candidates": len(rows), "total_sets": len(sets), "limit": limit,
    }


def _human(n: float) -> str:
    for unit, scale in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} B"


def format_dupes(res: dict, limit: int = 20) -> str:
    if not res["groups"]:
        return (f"(no duplicates found · {res['candidates']} candidates, "
                f"{res['hashed']} hashed, {res['skipped']} skipped)")
    home = str(Path.home())
    out = [f"{res['total_sets']} duplicate sets · {_human(res['wasted'])} reclaimable · "
           f"{res['hashed']} hashed this run · {res['skipped']} skipped"]
    for g in res["groups"][:limit]:
        n = len(g["files"])
        extra = f", +{g['hardlinks']} hardlinks" if g["hardlinks"] else ""
        out.append(f"  {_human(g['wasted'])}  ({n} copies of {_human(g['size'])}{extra})")
        for f in g["files"][:6]:
            p = f["path"]
            out.append("    " + ("~" + p[len(home):] if p.startswith(home) else p))
        if n > 6:
            out.append(f"    … {n - 6} more")
    if len(res["groups"]) > limit:
        out.append(f"… {len(res['groups']) - limit} more sets (--limit)")
    return "\n".join(out)
