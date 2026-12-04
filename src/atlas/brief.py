"""One-call project briefing: what this is, where to start, what changed.

The bet of v0.2: a map only saves tokens if it *replaces* a round trip. `brief`
answers the question an agent actually asks when resuming a project, in one
call, without opening a file.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import tomllib
from pathlib import Path

from . import config as cfgmod
from . import fresh
from . import peek as peekmod
from .paths import like_prefix, under
from .tokens import est

ENTRY = {
    "main.py", "app.py", "cli.py", "server.py", "manage.py", "principal.py",
    "main.rs", "main.go", "program.cs", "startup.cs", "index.js", "index.ts",
    "app.js", "app.tsx", "app.jsx", "main.ts", "index.html",
}
NOISE = {
    "os", "sys", "re", "json", "pathlib", "typing", "time", "subprocess",
    "shutil", "argparse", "math", "datetime", "collections", "dataclasses",
    "itertools", "functools", "logging", "tempfile", "textwrap",
    "__future__", "unittest", "pytest", "random", "hashlib", "socket",
    "signal", "threading", "multiprocessing", "asyncio", "glob", "csv", "io",
    "struct", "platform", "ctypes", "tkinter", "urllib", "http", "base64",
    "zlib", "tarfile", "zipfile", "xml", "html", "warnings", "traceback",
}
IMPORT_RE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", re.M)
REQUIRE_RE = re.compile(r"require\(\s*['\"]([^'\"]+)")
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


def _text(p: Path, cfg: dict | None, sens: set[str] | None = None) -> str:
    """Every brief read goes through the gated primitive, size-capped."""
    return peekmod.read_safe(p, cfg, limit=65536, sensitive=sens) or ""


def _title(p: Path, cfg: dict | None = None,
           sens: set[str] | None = None) -> str:
    for line in _text(p, cfg, sens).splitlines()[:8]:
        line = line.strip()
        if line and not line.startswith("---"):
            return line.lstrip("# ").strip()[:90]
    return ""


def _first_prose(p: Path, limit: int = 20, cfg: dict | None = None,
                 sens: set[str] | None = None) -> str:
    for line in _text(p, cfg, sens).splitlines()[:limit]:
        line = line.strip()
        if (line and not line.startswith(("#", ">", "---", "![", "|", "*"))
                and not line.startswith("- [")):
            return line[:120]
    return ""


def _manifest_deps(root: Path, cfg: dict | None = None,
                   sens: set[str] | None = None) -> list[str]:
    out: list[str] = []

    def add(name: str) -> None:
        name = name.strip().strip(",")
        if name and name not in out:
            out.append(name)

    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(_text(pkg, cfg, sens))
            for section in ("dependencies", "devDependencies"):
                for name in data.get(section) or {}:
                    add(name)
        except (OSError, ValueError):
            pass
    py = root / "pyproject.toml"
    if py.is_file():
        try:
            data = tomllib.loads(_text(py, cfg, sens))
            for spec in (data.get("project", {}).get("dependencies") or []):
                add(re.split(r"[<>=!~;\[ ]", spec)[0])
        except (OSError, ValueError):
            pass
    req = root / "requirements.txt"
    if req.is_file():
        try:
            for line in _text(req, cfg, sens).splitlines():
                line = line.strip()
                if line and not line.startswith(("#", "-")):
                    add(re.split(r"[<>=!~;\[ ]", line)[0])
        except OSError:
            pass
    cargo = root / "Cargo.toml"
    if cargo.is_file():
        try:
            in_deps = False
            for line in _text(cargo, cfg, sens).splitlines():
                line = line.strip()
                if line.startswith("["):
                    in_deps = line == "[dependencies]"
                elif in_deps and "=" in line:
                    add(line.split("=")[0])
        except OSError:
            pass
    return _rank_deps(out)


PRIORITY = (
    "next", "react", "vue", "nuxt", "svelte", "express", "nestjs", "prisma",
    "tailwind", "vite", "fastapi", "django", "flask", "torch", "transformers",
    "sqlalchemy", "pydantic", "mcp", "watchdog", "playwright", "electron",
    "tauri", "three",
)


def _rank_deps(deps: list[str]) -> list[str]:
    """Frameworks first: a brief that lists @types before `next` is useless."""
    head, tail = [], []
    for d in deps:
        low = d.lower()
        (head if any(p in low for p in PRIORITY) else tail).append(d)
    return (head + tail)[:10]


def _uses(paths: list[Path], cfg: dict | None = None,
          sens: set[str] | None = None) -> list[str]:
    seen: dict[str, int] = {}
    for p in paths:
        text = _text(p, cfg, sens)[:20000]
        for m in IMPORT_RE.finditer(text):
            name = m.group(1)
            if name not in NOISE and not name.startswith("_"):
                seen[name] = seen.get(name, 0) + 1
        for m in REQUIRE_RE.finditer(text):
            name = m.group(1).split("/")[0]
            if not name.startswith("."):
                seen[name] = seen.get(name, 0) + 1
    return [n for n, _ in sorted(seen.items(), key=lambda x: -x[1])[:6]]


def _ago(ts: float) -> str:
    d = max(0, int(time.time() - ts))
    for unit, n in (("d", 86400), ("h", 3600), ("min", 60)):
        if d >= n:
            return f"{d // n}{unit} ago"
    return "just now"


def _hsize(n: float) -> str:
    for unit, scale in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= scale:
            return f"{n / scale:.1f} {unit}"
    return f"{int(n)} B"


def brief(conn, target: str | Path, budget: int = 450,
          cfg: dict | None = None) -> str:
    cfg = cfg if cfg is not None else cfgmod.load()
    target = Path(target).expanduser().resolve()
    sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
    row = _dir_row(conn, target)
    if row is None:
        return f"(not indexed: {target})"
    root, did = row["path"], row["id"]
    depth = len(Path(root).parts)

    prefix = like_prefix(root)
    files, dirs, total, alloc, newest = conn.execute(
        """SELECT COUNT(*), 0, COALESCE(SUM(f.size), 0),
                  COALESCE(SUM(f.alloc_bytes), 0), COALESCE(MAX(f.mtime), 0)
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
        """SELECT id, parent_id, path, file_count, summary FROM dirs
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

    top = sorted(((Path(r["path"]).name + "/", subtree(r["id"]), r["summary"] or "")
                  for r in kids.get(did, [])), key=lambda x: -x[1])[:4]

    langs = []
    for r in conn.execute(
        """SELECT f.ext, COUNT(*) AS n FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\') AND f.ext IS NOT NULL
           GROUP BY f.ext ORDER BY n DESC LIMIT 4""",
        (root, prefix),
    ):
        langs.append(f"{LANG.get(r['ext'], r['ext'])} {r['n']}")

    lines = [f"# {Path(root).name}/  ·  {files:,} files · {n_dirs:,} dirs · "
             f"{_hsize(total)}" + (f" ({_hsize(alloc)} disk)"
                                   if alloc and total and abs(alloc - total) > 0.01 * total
                                   else "")]
    lines.append(fresh.line())
    if docs:
        lines.append("docs: " + ", ".join(docs[:4]))
        for name in docs[:2]:
            title = _title(Path(root) / name, cfg, sens)
            if title:
                lines.append(f"  {name}: {title}")
        about = _first_prose(Path(root) / docs[0], cfg=cfg, sens=sens)
        if about:
            lines.append("about: " + about)
        for st_name in docs:
            if st_name.lower().startswith(("status", "todo")):
                state = _first_prose(Path(root) / st_name, cfg=cfg, sens=sens)
                if state:
                    lines.append("state: " + state)
                break
    if entries:
        lines.append("entry: " + ", ".join(entries[:5]))
    if top:
        lines.append("layout: " + " | ".join(
            f"{n} {c}" + (f" ({s[:60]})" if s else "") for n, c, s in top))
    if langs:
        lines.append("lang: " + " · ".join(langs))
    uses = _uses([Path(root) / e for e in entries[:5] if (Path(root) / e).is_file()], cfg, sens)
    if uses:
        lines.append("uses: " + ", ".join(uses))
    deps = _manifest_deps(Path(root), cfg, sens)
    if deps:
        lines.append("deps: " + ", ".join(deps))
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
