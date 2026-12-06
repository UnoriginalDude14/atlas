"""Directory hygiene: empty, junk, stale — deterministic signals only.

No "this looks useless" guessing. Empty = zero files in the subtree; junk =
name patterns we can defend; stale = newest file older than N days.
"""

from __future__ import annotations

import time
from pathlib import Path

from . import fresh
from .paths import like_prefix

JUNK_SUFFIX = (".bak", ".tmp", ".part", ".crdownload", ".vmem", ".swp", ".old")
JUNK_NAMES = {"desktop.ini", ".ds_store", "thumbs.db"}


def _junk(conn, root: str, prefix: str):
    conds = ["lower(f.name) LIKE '~$%'"]
    conds += ["lower(f.name) = ?" for _ in JUNK_NAMES]
    conds += ["lower(f.name) LIKE ?" for _ in JUNK_SUFFIX]
    params = [root, prefix, *JUNK_NAMES]
    params += ["%" + s for s in JUNK_SUFFIX]
    return conn.execute(
        f"""SELECT f.dir_id, COUNT(*) AS n, COALESCE(SUM(f.size),0) AS b
            FROM files f JOIN dirs d ON d.id = f.dir_id
            WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\') AND ({" OR ".join(conds)})
            GROUP BY f.dir_id""",
        params,
    ).fetchall()


def _human(n: float) -> str:
    for unit, scale in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} B"


def collect(conn, target: str | Path, include_junk: bool = False):
    target = Path(target).expanduser()
    row = conn.execute(
        "SELECT id, path FROM dirs WHERE path = ? OR ? LIKE path || ? "
        "ORDER BY depth DESC LIMIT 1",
        (str(target), str(target), "/%"),
    ).fetchone()
    if row is None:
        return [], str(target), None
    root, did = row["path"], row["id"]
    prefix = like_prefix(root)
    nodes = {}
    for r in conn.execute(
        "SELECT id, parent_id, path, name, depth, file_count, total_bytes, "
        "newest_mtime, summary FROM dirs WHERE path = ? OR path LIKE ? ESCAPE '\\'",
        (root, prefix),
    ):
        d = dict(r)
        d.update(files=0, bytes=0, mtime=0, junk=0, junk_bytes=0, kids=[])
        nodes[d["id"]] = d
    for r in conn.execute(
        """SELECT f.dir_id, COUNT(*) n, COALESCE(SUM(f.size),0) b, MAX(f.mtime) m
           FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE d.path = ? OR d.path LIKE ? ESCAPE '\\' GROUP BY f.dir_id""",
        (root, prefix),
    ):
        d = nodes.get(r["dir_id"])
        if d:
            d["files"], d["bytes"], d["mtime"] = r["n"], r["b"], r["m"] or 0
    if include_junk:
        for r in _junk(conn, root, prefix):
            d = nodes.get(r["dir_id"])
            if d:
                d["junk"], d["junk_bytes"] = r["n"], r["b"]
    for d in sorted(nodes.values(), key=lambda x: -x["depth"]):
        p = nodes.get(d["parent_id"])
        if p is not None:
            p["kids"].append(d["id"])
            p["files"] += d["files"]
            p["bytes"] += d["bytes"]
            p["mtime"] = max(p["mtime"], d["mtime"])
    return list(nodes.values()), root, did


def render(conn, target, mode: str = "list", days: int = 365, limit: int = 30) -> str:
    nodes, root, did = collect(conn, target, include_junk=(mode == "junk"))
    if not nodes:
        return f"(not indexed: {target})"
    by_id = {d["id"]: d for d in nodes}
    home = str(Path.home())
    now = time.time()

    def rel(d):
        p = d["path"]
        return "~" + p[len(home):] if p.startswith(home) else p

    if mode == "empty":
        rows = [d for d in nodes if d["files"] == 0 and d["id"] != did]
        rows.sort(key=lambda d: d["path"])
        head = f"{len(rows)} directories with no indexed file in subtree"
        body = [f"  {rel(d)}/" for d in rows[:limit]]
    elif mode == "junk":
        rows = [d for d in nodes if d["junk"]]
        rows.sort(key=lambda d: -d["junk_bytes"])
        total = sum(d["junk"] for d in rows)
        head = f"{total} junk-name candidates · {_human(sum(d['junk_bytes'] for d in rows))}"
        body = [f"  {_human(d['junk_bytes'])}  {d['junk']} files  {rel(d)}/"
                for d in rows[:limit]]
    elif mode == "stale":
        cutoff = now - days * 86400
        rows = [d for d in nodes if d["files"] and d["mtime"] and d["mtime"] < cutoff]
        rows.sort(key=lambda d: d["mtime"])
        head = f"{len(rows)} directories with no indexed file newer than {days} days"
        body = [f"  {fresh.human_age(now - d['mtime'])}  {d['files']} files  {rel(d)}/"
                for d in rows[:limit]]
    else:
        rows = [by_id[k] for k in by_id[did]["kids"]]
        rows.sort(key=lambda d: -d["files"])
        head = (f"{Path(root).name}/  ·  {by_id[did]['files']:,} files  ·  "
                f"{_human(by_id[did]['bytes'])}")
        body = [f"  {d['name']}/  {d['files']:,} files  {_human(d['bytes'])}"
                + (f"  — {d['summary'][:60]}" if d["summary"] else "")
                for d in rows[:limit]]
    out = [head, fresh.line(), *body]
    if len(rows) > limit:
        out.append(f"… {len(rows) - limit} more (--limit)")
    return "\n".join(out)
