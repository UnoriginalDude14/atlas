"""Token-budgeted map generation."""

from __future__ import annotations

import math
import os
import time
from pathlib import Path

from . import fresh
from .paths import like_prefix, under
from .tokens import est

CODE_EXTS = {
    "py", "js", "ts", "tsx", "jsx", "c", "h", "cpp", "hpp", "cc", "cs", "rs",
    "go", "java", "kt", "rb", "php", "swift", "lua", "sh", "sql", "css", "scss",
    "html", "vue", "svelte", "ex", "exs", "erl", "hs", "ml", "clj", "dart",
}


def _short(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


def _load(conn, target: str | None = None):
    """Load the index (or only the subtree under `target`, which is 10-20x cheaper)."""
    root = None
    if target:
        row = conn.execute(
            "SELECT path FROM dirs WHERE path = ? OR ? LIKE path || ? "
            "ORDER BY depth DESC LIMIT 1",
            (target, target, os.sep + "%"),
        ).fetchone()
        if row:
            root = row["path"]
    where, params = ("", ()) if root is None else (
        " WHERE path = ? OR path LIKE ? ESCAPE '\\'", (root, like_prefix(root)),
    )
    rows = conn.execute(
        f"""SELECT id, parent_id, path, name, depth, file_count, total_bytes,
                  newest_mtime, is_place, access_count, last_access
           FROM dirs{where}""",
        params,
    ).fetchall()
    dirs = {}
    children: dict[int, list[int]] = {}
    for r in rows:
        d = dict(r)
        d["files"] = 0
        d["bytes"] = 0
        d["abytes"] = 0
        d["mtime"] = 0
        d["exts"] = {}
        d["kids"] = []
        dirs[d["id"]] = d
        if d["parent_id"] is not None:
            children.setdefault(d["parent_id"], []).append(d["id"])

    # live aggregates: files table is the truth (watcher keeps it fresh)
    scope, scope_params = ("", ()) if root is None else (
        " WHERE d.path = ? OR d.path LIKE ? ESCAPE '\\'", (root, like_prefix(root)),
    )
    for r in conn.execute(
        f"""SELECT f.dir_id, COUNT(*) AS n, COALESCE(SUM(f.size),0) AS b,
                   COALESCE(SUM(f.alloc_bytes),0) AS ab, MAX(f.mtime) AS m
            FROM files f JOIN dirs d ON d.id = f.dir_id{scope}
            GROUP BY f.dir_id""",
        scope_params,
    ):
        d = dirs.get(r["dir_id"])
        if d:
            d["files"], d["bytes"], d["mtime"] = r["n"], r["b"], r["m"] or 0
            d["abytes"] = r["ab"]
    for r in conn.execute(
        f"""SELECT f.dir_id, COALESCE(f.ext,'?') AS ext, COUNT(*) AS n
            FROM files f JOIN dirs d ON d.id = f.dir_id{scope}
            GROUP BY f.dir_id, f.ext""",
        scope_params,
    ):
        d = dirs.get(r["dir_id"])
        if d:
            d["exts"][r["ext"]] = d["exts"].get(r["ext"], 0) + r["n"]
            if r["ext"] in CODE_EXTS:
                d["exts"]["_code"] = d["exts"].get("_code", 0) + r["n"]

    # bottom-up: fold children into parents
    order = sorted(dirs.values(), key=lambda d: d["depth"], reverse=True)
    for d in order:
        p = dirs.get(d["parent_id"])
        if p is None:
            continue
        p["files"] += d["files"]
        p["bytes"] += d["bytes"]
        p["abytes"] += d["abytes"]
        p["mtime"] = max(p["mtime"], d["mtime"])
        for e, n in d["exts"].items():
            p["exts"][e] = p["exts"].get(e, 0) + n
        p["kids"].append(d["id"])
    return dirs


def _score(d, now: float, half_life_days: float) -> float:
    ac = d.get("access_count") or 0
    la = d.get("last_access") or 0
    half = max(1.0, half_life_days) * 86400
    frec = min(1.0, (ac * 0.5 ** ((now - la) / half)) / 8) if la else 0.0
    m = d.get("mtime") or 0
    days = (now - m) / 86400 if m else 999
    rec = 1 / (1 + days / 30)
    place = 1.0 if d.get("is_place") else 0.0
    code = min(1.0, d["exts"].get("_code", 0) / max(1, d["files"]))
    size = min(1.0, math.log10(1 + d["files"]) / 5)
    return 0.30 * frec + 0.20 * rec + 0.20 * place + 0.10 * code + 0.20 * size


def _hbytes(n: float) -> str:
    for unit, scale in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} B"


def _line(d, depth: int, now: float, half_life: float, show_bytes: bool = False) -> str:
    indent = "  " * depth
    exts = sorted(
        ((e, n) for e, n in d["exts"].items() if e not in ("_code", "?")),
        key=lambda kv: -kv[1],
    )[:3]
    types = "·".join(e for e, _ in exts) if exts else "-"
    rec = 1 / (1 + max(0.0, (now - d["mtime"]) / 86400) / 30) if d["mtime"] else 0
    heat = "hot" if rec > 0.6 else ("warm" if rec > 0.2 else "cold")
    files = f"{d['files']:,}" if d["files"] else "0"
    size = ""
    if show_bytes and d["files"]:
        if d.get("abytes") and abs(d["abytes"] - d["bytes"]) > 0.01 * max(1, d["bytes"]):
            size = f"  {_hbytes(d['bytes'])} ({_hbytes(d['abytes'])} disk)"
        else:
            size = f"  {_hbytes(d['bytes'])}"
    return f"{indent}{d['name']}/  {files} files{size}  {types}  {heat}"


def build(conn, cfg: dict, root: str | None = None, budget: int = 800,
          max_depth: int = 4, show_bytes: bool = False) -> str:
    target = str(Path(root).expanduser()) if root else str(Path.home())
    dirs = _load(conn, target)
    if not dirs:
        return "(empty index — run `atlas index`)"

    now = time.time()
    half = cfg.get("map", {}).get("half_life_days", 14)
    place_paths = {str(Path(v["path"]).expanduser()) for v in cfg.get("places", {}).values()}
    for d in dirs.values():
        d["is_place"] = 1 if d["path"] in place_paths else d["is_place"]

    node = next((d for d in dirs.values() if d["path"] == target), None)
    if node is None:
        node = max(
            (d for d in dirs.values() if target.startswith(d["path"])),
            key=lambda d: len(d["path"]),
            default=None,
        )
    if node is None:
        return f"(no indexed directory under {target})"

    prefix = under(node["path"])
    n_dirs = sum(1 for d in dirs.values()
                 if d["path"] == node["path"] or d["path"].startswith(prefix))
    header = f"# {_short(node['path'])}/  ·  {node['files']:,} files  ·  {n_dirs:,} dirs"
    if show_bytes and node["bytes"]:
        header += f"  ·  {_hbytes(node['bytes'])}"
        if node["abytes"] and abs(node["abytes"] - node["bytes"]) > 0.01 * node["bytes"]:
            header += f" ({_hbytes(node['abytes'])} disk)"
    places = ", ".join(cfg.get("places", {}).keys()) or "-"
    out = [header, fresh.line(), f"places: {places}"]
    used = est("\n".join(out))

    def emit(node_id: int, depth: int, cap: int) -> int:
        """Emit children of node_id, spending at most `cap` tokens.

        Each child gets a score-proportional share with a floor, so one hot
        branch cannot starve its siblings (the greedy-DFS failure).
        """
        nonlocal used
        kids = sorted(
            (dirs[k] for k in dirs[node_id]["kids"]),
            key=lambda d: (-_score(d, now, half), d["name"].lower()),
        )
        if not kids:
            return 0
        scores = [_score(k, now, half) for k in kids]
        total = sum(scores) or 1.0
        spent = 0
        for i, k in enumerate(kids):
            if depth + 1 > max_depth:
                return spent
            line = _line(k, depth + 1, now, half, show_bytes)
            cost = est(line)
            share = max(50, int(cap * scores[i] / total))
            if used + cost > budget or spent + cost > cap:
                out.append(f"{'  ' * (depth + 1)}…{len(kids) - i} more")
                used += 4
                return spent
            out.append(line)
            used += cost
            spent += cost
            if depth + 1 < max_depth and (
                i < 5 or scores[i] >= 0.45 or k["is_place"] or k["files"] >= 5000
            ):
                spent += emit(k["id"], depth + 1, max(50, min(share, cap - spent)))
        return spent

    emit(node["id"], 0, budget)

    # Root files of a small project: one line instead of an extra ls round-trip.
    if node["files"] <= 2000:
        n_root = conn.execute(
            "SELECT COUNT(*) FROM files WHERE dir_id = ?", (node["id"],)
        ).fetchone()[0]
        if 0 < n_root <= 15:
            rows = conn.execute(
                "SELECT name FROM files WHERE dir_id = ? ORDER BY name", (node["id"],)
            ).fetchall()
            names = [r["name"] if len(r["name"]) <= 24 else r["name"][:23] + "…"
                     for r in rows]
            line = "  files: " + ", ".join(names)
            cost = est(line)
            if used + cost <= budget:
                out.append(line)
    return "\n".join(out)
