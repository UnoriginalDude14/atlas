"""One-call project briefing: what this is, where to start, what changed.

The bet of v0.2: a map only saves tokens if it *replaces* a round trip. `brief`
answers the question an agent actually asks when resuming a project, in one
call, without opening a file.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

from .paths import like_prefix, under
from .tokens import est

ENTRY = {
    "main.py", "app.py", "cli.py", "server.py", "manage.py", "principal.py",
    "main.rs", "main.go", "program.cs", "index.js", "index.ts", "app.js",
    "app.tsx", "app.jsx", "main.ts", "index.html",
}
LANG = {
    "py": "python", "cs": "c#", "ts": "typescript", "tsx": "tsx", "js": "javascript",
    "jsx": "jsx", "rs": "rust", "go": "go", "java": "java", "cpp": "c++",
    "cc": "c++", "c": "c", "h": "c", "sh": "shell", "md": "markdown",
    "html": "html", "css": "css", "json": "json", "toml": "toml", "yml": "yaml",
}
DOCS = ("readme", "status", "todo", "changelog", "contributing", "notes")


def _dir_row(conn, target: Path):
    return conn.execute(
        "SELECT id, path FROM dirs WHERE path = ? OR ? LIKE path || ? "
        "ORDER BY depth DESC LIMIT 1",
        (str(target), str(target), os.sep + "%"),
    ).fetchone()


def _git(path: Path, *args: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-C", str(path), *args],
            capture_output=True, text=True, timeout=3,
        )
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _title(p: Path) -> str:
    try:
        with p.open(errors="replace") as fh:
            for _ in range(8):
                line = fh.readline().strip()
                if line and not line.startswith("---"):
                    return line.lstrip("# ").strip()[:90]
    except OSError:
        pass
    return ""


def _ago(ts: float) -> str:
    d = max(0, int(time.time() - ts))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if d >= n:
            return f"{d // n}{unit} ago"
    return "just now"


def brief(conn, target: str | Path, budget: int = 450) -> str:
    target = Path(target).expanduser().resolve()
    row = _dir_row(conn, target)
    if row is None:
        return f"(not indexed: {target})"
    root, did = row["path"], row["id"]
    depth = len(Path(root).parts)

    prefix = like_prefix(root)
    files, dirs, total, newest = conn.execute(
        """SELECT COUNT(*), 0, COALESCE(SUM(f.size), 0), COALESCE(MAX(f.mtime), 0)
           FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE d.path = ? OR d.path LIKE ? ESCAPE '\\'""",
        (root, prefix),
    ).fetchone()
    n_dirs = conn.execute(
        "SELECT COUNT(*) FROM dirs WHERE path = ? OR path LIKE ? ESCAPE '\\'",
        (root, prefix),
    ).fetchone()[0]

    docs = []
    for r in conn.execute(
        """SELECT f.name, f.mtime FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE d.path = ? ORDER BY f.name""",
        (root,),
    ):
        low = r["name"].lower()
        if any(low.startswith(x) for x in DOCS) and low.endswith((".md", ".txt", ".rst")):
            docs.append(r["name"])

    entries = []
    for r in conn.execute(
        """SELECT f.name, d.path FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\')
             AND f.name IN (%s)
           ORDER BY d.depth, f.name LIMIT 6""" % ",".join("?" * len(ENTRY)),
        (root, prefix, *ENTRY),
    ):
        entries.append(os.path.join(r["path"], r["name"]).replace(root + os.sep, "", 1))

    recent = []
    for r in conn.execute(
        """SELECT f.name, d.path, f.mtime FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\')
           ORDER BY f.mtime DESC LIMIT 3""",
        (root, prefix),
    ):
        rel = os.path.join(r["path"], r["name"]).replace(root + os.sep, "", 1)
        recent.append(f"{rel} ({_ago(r['mtime'])})")

    rows = conn.execute(
        """SELECT id, parent_id, path, file_count FROM dirs
           WHERE path = ? OR path LIKE ? ESCAPE '\\'""",
        (root, prefix),
    ).fetchall()
    by_id = {r["id"]: r for r in rows}
    kids: dict[int, list] = {}
    for r in rows:
        kids.setdefault(r["parent_id"], []).append(r)

    def subtree(rid: int) -> int:
        n = by_id[rid]["file_count"] or 0
        for c in kids.get(rid, []):
            n += subtree(c["id"])
        return n

    top = sorted(((Path(r["path"]).name + "/", subtree(r["id"]))
                  for r in kids.get(did, [])), key=lambda x: -x[1])[:4]

    langs = []
    for r in conn.execute(
        """SELECT f.ext, COUNT(*) AS n FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\') AND f.ext IS NOT NULL
           GROUP BY f.ext ORDER BY n DESC LIMIT 4""",
        (root, prefix),
    ):
        langs.append(f"{LANG.get(r['ext'], r['ext'])} {r['n']}")

    lines = [f"# {Path(root).name}/  ·  {files:,} files · {n_dirs:,} dirs · {total / 1e6:.1f} MB"]
    if docs:
        lines.append("docs: " + ", ".join(docs[:4]))
        for name in docs[:2]:
            title = _title(Path(root) / name)
            if title:
                lines.append(f"  {name}: {title}")
    if entries:
        lines.append("entry: " + ", ".join(entries[:5]))
    if top:
        lines.append("layout: " + " | ".join(f"{n} {c}" for n, c in top))
    if langs:
        lines.append("lang: " + " · ".join(langs))
    pkg = Path(root) / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(errors="replace"))
            deps = list(data.get("dependencies") or {}) + list(data.get("devDependencies") or {})
            if deps:
                lines.append("deps: " + ", ".join(deps[:8]))
        except (OSError, ValueError):
            pass
    branch = _git(Path(root), "rev-parse", "--abbrev-ref", "HEAD")
    if branch:
        dirty = _git(Path(root), "status", "--porcelain")
        n = len([x for x in dirty.splitlines() if x.strip()])
        lines.append(f"git: {branch}" + (f" · {n} uncommitted" if n else " · clean"))
    if recent:
        lines.append("recent: " + " · ".join(recent))
    lines.append(f"last activity: {_ago(newest)}")

    out = []
    for line in lines:
        if est("\n".join(out + [line])) > budget and out:
            break
        out.append(line)
    return "\n".join(out)
