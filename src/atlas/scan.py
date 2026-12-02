"""Secret inventory: names always, contents only on explicit deep scan."""

from __future__ import annotations

import time
from pathlib import Path

from . import audit
from . import secrets

TEXT_EXT = {e.lstrip(".").lower() for e in secrets.TEXT_EXTS}
NAME_RULE_NAMES = {rule for rule, _ in secrets.NAME_RULES} | {r for _, r in secrets.PATH_RULES}
# Vendored runtimes are huge and full of test fixtures; a deep scan over them
# buries the real hits. Names are still inventoried, contents are skipped.
SKIP_CONTENT = ("/site-packages/", "/dist-packages/", "/node_modules/",
                "/lib/python3.", "/Applications/", "/.venv/", "/venvs/",
                "/plugins/android-ndk/")


def _short(p: str) -> str:
    home = str(Path.home())
    return "~" + p[len(home):] if p.startswith(home) else p


def scan(conn, cfg: dict, deep: bool = False, limit: int = 30) -> str:
    rows = conn.execute(
        """SELECT f.name, f.size, f.ext, d.path AS dir
           FROM files f JOIN dirs d ON d.id = f.dir_id"""
    ).fetchall()
    hits: dict[str, list[str]] = {}
    scanned = 0
    for r in rows:
        p = Path(r["dir"]) / r["name"]
        rule = secrets.classify(p)
        if rule:
            hits.setdefault(rule, []).append(str(p))
            continue
        if deep and r["size"] and r["size"] <= 1_000_000 and (r["ext"] or "").lower() in TEXT_EXT \
                and not any(s in str(p) for s in SKIP_CONTENT):
            found = secrets.scan_content(p)
            scanned += 1
            for x in found:
                hits.setdefault(x, []).append(str(p))

    for src in ({"name", "content"} if deep else {"name"}):
        conn.execute("DELETE FROM sensitive WHERE source = ?", (src,))
    now = int(time.time())
    conn.executemany(
        "INSERT OR REPLACE INTO sensitive(path, rule, detected_at, source) VALUES (?,?,?,?)",
        [(p, rule, now, "name" if rule in NAME_RULE_NAMES else "content")
         for rule, paths in hits.items() for p in paths],
    )
    conn.commit()
    if deep:
        audit.log(conn, "scan", "scan", "index", detail=f"{scanned} text files read")

    total = sum(len(v) for v in hits.values())
    lines = [f"secret inventory · {total} match(es) across {len(hits)} rule(s)"
             + (f" · {scanned} text files read" if deep else " · names only")]
    for rule in sorted(hits):
        lines.append(f"  {rule:20} {len(hits[rule]):4}  (blocked)")
    shown = 0
    for rule in sorted(hits):
        for p in sorted(hits[rule]):
            if shown >= limit:
                break
            lines.append(f"    {_short(p)}  [{rule}]")
            shown += 1
    if total > shown:
        lines.append(f"    …{total - shown} more")
    denied = cfg.get("deny", {}).get("paths", [])
    if denied:
        more = " …" if len(denied) > 8 else ""
        lines.append("deny-list (never indexed): " + ", ".join(denied[:8]) + more)
    return "\n".join(lines)
