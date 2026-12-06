"""One-call cross-project index (`atlas projects`).

Finds indexed project roots (git repositories or top-level manifest directories)
so a cold-starting agent can orient across the machine in a single budgeted call.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

from . import brief as briefmod
from . import fresh
from .paths import like_prefix, under
from .tokens import est

MARKERS = {
    "pyproject.toml", "package.json", "cargo.toml", "go.mod",
    "composer.json", "pom.xml", "build.gradle",
}


def _git_info(p: Path) -> str:
    if not (p / ".git").exists():
        return ""
    # A repo's config can set core.fsmonitor to an arbitrary command, which
    # `git status` executes. Never run repo-controlled hooks/programs while
    # merely listing projects.
    base = ["git", "-C", str(p), "-c", "core.fsmonitor=false"]
    try:
        br = subprocess.run(
            base + ["rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=2,
        ).stdout.strip()
        st = subprocess.run(
            base + ["status", "--porcelain"],
            capture_output=True, text=True, timeout=2,
        ).stdout.splitlines()
        if not br:
            return ""
        return f"{br} · {len(st)} dirty" if st else f"{br} · clean"
    except (OSError, subprocess.SubprocessError):
        return ""


def _resolve_root(cfg: dict, in_path: str | None) -> Path | None:
    if not in_path:
        return None
    place = cfg.get("places", {}).get(in_path)
    if place:
        return Path(place["path"]).expanduser()
    return Path(in_path).expanduser()


def list_projects(conn, cfg: dict, in_path: str | None = None,
                  budget: int = 450, limit: int = 25) -> str:
    root = _resolve_root(cfg, in_path)
    scope_where = ""
    params: list = []
    if root is not None:
        rstr = str(root).rstrip("/\\") or str(root)
        scope_where = " WHERE (d.path = ? OR d.path LIKE ? ESCAPE '\\')"
        params = [rstr, like_prefix(rstr)]

    # Candidate directories: either hold a known project manifest file, or have
    # a `.git` entry on disk among shallow/top dirs.
    dir_rows = conn.execute(
        f"SELECT id, parent_id, path, name, depth, summary FROM dirs d{scope_where}",
        params,
    ).fetchall()
    if not dir_rows:
        return "(no indexed directories)"

    dirs_by_id = {}
    for r in dir_rows:
        d = dict(r)
        d["files"] = 0
        d["mtime"] = 0
        d["langs"] = {}
        d["has_marker"] = False
        dirs_by_id[d["id"]] = d

    file_rows = conn.execute(
        f"""SELECT f.dir_id, f.name, COALESCE(f.ext, '') AS ext, f.mtime
            FROM files f JOIN dirs d ON d.id = f.dir_id{scope_where}""",
        params,
    ).fetchall()
    for r in file_rows:
        d = dirs_by_id.get(r["dir_id"])
        if not d:
            continue
        d["files"] += 1
        if (r["mtime"] or 0) > d["mtime"]:
            d["mtime"] = r["mtime"] or 0
        ext = (r["ext"] or "").lower()
        if ext in briefmod.LANG:
            lang = briefmod.LANG[ext]
            d["langs"][lang] = d["langs"].get(lang, 0) + 1
        if r["name"].lower() in MARKERS:
            d["has_marker"] = True

    # Roll up file counts, languages, and newest mtime bottom-up.
    for d in sorted(dirs_by_id.values(), key=lambda x: -x["depth"]):
        p = dirs_by_id.get(d["parent_id"])
        if p is not None:
            p["files"] += d["files"]
            p["mtime"] = max(p["mtime"], d["mtime"])
            for k, v in d["langs"].items():
                p["langs"][k] = p["langs"].get(k, 0) + v

    # Detect project roots: .git on disk OR manifest marker; prefer outermost git
    # repo so monorepo subdirs (like workless/frontend) don't clutter the list.
    candidates = []
    for d in dirs_by_id.values():
        if d["files"] == 0:
            continue
        p = Path(d["path"])
        is_git = (p / ".git").exists()
        if is_git or d["has_marker"]:
            d["is_git"] = is_git
            candidates.append(d)

    # Collapse nested sub-projects inside a git repo parent.
    candidates.sort(key=lambda d: d["depth"])
    git_roots: list[str] = []
    kept = []
    for d in candidates:
        path_str = d["path"]
        if any(path_str.startswith(under(gr)) for gr in git_roots):
            continue
        kept.append(d)
        if d["is_git"]:
            git_roots.append(path_str)

    if not kept:
        return "(no projects detected)"

    kept.sort(key=lambda d: (-d["mtime"], -d["files"]))
    home = str(Path.home())
    now = time.time()

    header = f"# projects ({len(kept)} detected)"
    if root is not None:
        rdisp = "~" + str(root)[len(home):] if str(root).startswith(home) else str(root)
        header = f"# projects in {rdisp}/ ({len(kept)} detected)"
    out = [header, fresh.line()]
    used = est("\n".join(out))
    shown = 0

    for d in kept[:limit]:
        p = d["path"]
        disp = "~" + p[len(home):] if p.startswith(home) else p
        top_lang = max(d["langs"].items(), key=lambda kv: kv[1])[0] if d["langs"] else "-"
        age = fresh.human_age(now - d["mtime"]) if d["mtime"] else "-"
        git = _git_info(Path(p)) if d["is_git"] else ""
        parts = [f"  {d['name']}/", f"{d['files']}f", top_lang, age]
        if git:
            parts.append(git)
        line = "  ".join(parts) + f"  ({disp})"
        if d.get("summary"):
            line += f" — {d['summary'][:65]}"
        cost = est(line) + 1
        if shown > 0 and used + cost > budget:
            break
        out.append(line)
        used += cost
        shown += 1

    if len(kept) > shown:
        out.append(f"… {len(kept) - shown} more projects (raise --budget or --limit)")
    return "\n".join(out)
