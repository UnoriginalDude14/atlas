"""Secret-gated, token-budgeted content search (`atlas grep`).

Delegates scanning to `rg` when available (with a pure-Python fallback),
enforces Atlas's deny/secret/symlink gates on every match, and caps output
under an estimated token budget.
"""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

from . import audit
from . import config as cfgmod
from . import fresh
from . import secrets
from .peek import _has_symlink
from .tokens import est

MAX_LINE_CHARS = 120


def _resolve_root(cfg: dict, in_path: str | None) -> Path:
    if not in_path:
        return Path.cwd()
    place = cfg.get("places", {}).get(in_path)
    if place:
        return Path(place["path"]).expanduser()
    return Path(in_path).expanduser()


def _blocked_globs(root: Path, blocked: set[str]) -> list[str]:
    """rg globs for paths Atlas must not even read (denied/sensitive)."""
    args: list[str] = []
    for s in blocked:
        try:
            rel = Path(s).relative_to(root)
        except ValueError:
            continue
        if str(rel) in ("", "."):
            continue
        args += ["--glob", "!" + str(rel), "--glob", "!" + str(rel) + "/**"]
    return args


def _iter_rg(root: Path, pattern: str, ext: str | None,
             case_sensitive: bool, max_per_file: int,
             blocked: set[str] | None = None) -> list[tuple[str, int, str]]:
    cmd = [
        "rg",
        "--no-heading",
        "--line-number",
        "--color", "never",
        "--max-columns", str(MAX_LINE_CHARS * 2),
        "--max-count", str(max_per_file),
    ]
    if not case_sensitive:
        cmd.append("--ignore-case")
    if ext:
        cmd += ["--glob", f"*.{ext.lstrip('.')}"]
    if blocked:
        cmd += _blocked_globs(root, blocked)
    cmd += ["--", pattern, str(root)]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, errors="replace", timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode not in (0, 1):
        return []
    hits: list[tuple[str, int, str]] = []
    for line in proc.stdout.splitlines():
        # Format: path:line:text (if root is a file, rg omits path)
        parts = line.split(":", 2)
        if root.is_file() and len(parts) >= 2 and parts[0].isdigit():
            hits.append((str(root), int(parts[0]), parts[1] if len(parts) == 2 else parts[1] + ":" + parts[2]))
        elif len(parts) == 3 and parts[1].isdigit():
            hits.append((parts[0], int(parts[1]), parts[2]))
    return hits


def _iter_python(root: Path, pattern: str, ext: str | None,
                 case_sensitive: bool, max_per_file: int,
                 excluded, denied, sens: set[str] | None = None) -> list[tuple[str, int, str]]:
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        rx = re.compile(pattern, flags)
    except re.error:
        rx = re.compile(re.escape(pattern), flags)
    want_ext = ext.lower().lstrip(".") if ext else None
    hits: list[tuple[str, int, str]] = []
    candidates = [root] if root.is_file() else []
    if root.is_dir():
        for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
            dp = Path(dirpath)
            dirnames[:] = [
                d for d in dirnames
                if not (dp / d).is_symlink()
                and not excluded(dp / d)
                and not denied(dp / d)
            ]
            for fn in filenames:
                if want_ext and not fn.lower().endswith("." + want_ext):
                    continue
                candidates.append(dp / fn)
    for p in candidates:
        if (p.is_symlink() or excluded(p) or denied(p) or secrets.classify(p)
                or (sens and str(p) in sens)):
            continue
        try:
            if p.stat().st_size > 2 << 20:
                continue
            fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            continue
        count = 0
        try:
            with os.fdopen(fd, "rb") as fh:
                raw = fh.read()
            if b"\x00" in raw[:4096]:
                continue
            for idx, line in enumerate(raw.decode("utf-8", "replace").splitlines(), 1):
                if rx.search(line):
                    hits.append((str(p), idx, line))
                    count += 1
                    if count >= max_per_file:
                        break
        except OSError:
            continue
    return hits


def _file_rank(conn, paths: set[str]) -> dict[str, tuple[int, int]]:
    """Lookup (access_count, mtime) from the index for ranking matched files."""
    if conn is None or not paths:
        return {}
    ranks: dict[str, tuple[int, int]] = {}
    by_dir: dict[str, list[str]] = {}
    for s in paths:
        p = Path(s)
        by_dir.setdefault(str(p.parent), []).append(p.name)
    for dpath, names in by_dir.items():
        placeholders = ",".join("?" for _ in names)
        try:
            rows = conn.execute(
                f"""SELECT f.name, COALESCE(f.access_count, 0) AS ac, COALESCE(f.mtime, 0) AS m
                    FROM files f JOIN dirs d ON d.id = f.dir_id
                    WHERE d.path = ? AND f.name IN ({placeholders})""",
                (dpath, *names),
            ).fetchall()
            for r in rows:
                ranks[f"{dpath}/{r['name']}"] = (r["ac"], r["m"])
        except sqlite3.Error:
            pass
    return ranks


def grep(conn, cfg: dict, pattern: str, in_path: str | None = None,
         ext: str | None = None, budget: int = 600, max_matches: int = 40,
         case_sensitive: bool = False, tool: str = "grep") -> str:
    q = pattern.strip()
    if not q:
        return "(empty pattern)"
    root = _resolve_root(cfg, in_path)
    if _has_symlink(root):
        if conn is not None:
            audit.log(conn, tool, "refused", root, "symlink")
        return f"(refused: {root.name} is (or is inside) a symlink — not followed)"
    if secrets.classify(root) or cfgmod.is_denied(cfg, root):
        if conn is not None:
            audit.log(conn, tool, "refused", root, "deny-list")
        return f"(refused: {root} is protected — not searchable through Atlas)"
    if not root.exists():
        return f"(not found: {root})"

    excluded, denied = cfgmod.filters(cfg)
    sens: set[str] = set()
    if conn is not None:
        try:
            sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
        except sqlite3.Error:
            sens = set()

    blocked = set(sens)
    for pat in cfg.get("deny", {}).get("paths", []) or []:
        if not any(ch in pat for ch in "*?["):
            blocked.add(str(Path(pat).expanduser()))

    max_per_file = 5
    if shutil.which("rg"):
        raw_hits = _iter_rg(root, q, ext, case_sensitive, max_per_file, blocked)
    else:
        raw_hits = _iter_python(root, q, ext, case_sensitive, max_per_file,
                                excluded, denied, sens)

    # Gate every matched path before anything enters the output.
    safe_hits: list[tuple[str, int, str]] = []
    checked: dict[str, bool] = {}
    refused_files = 0
    for fpath, lineno, text in raw_hits:
        ok = checked.get(fpath)
        if ok is None:
            p = Path(fpath)
            if (fpath in sens or _has_symlink(p) or secrets.classify(p) is not None
                    or denied(p) or excluded(p)):
                ok = False
                refused_files += 1
            else:
                ok = True
            checked[fpath] = ok
        if ok:
            safe_hits.append((fpath, lineno, text))

    if conn is not None:
        audit.log(conn, tool, "read", root,
                  detail=f"grep /{q[:40]}/ -> {len(safe_hits)} hits ({refused_files} gated)")

    if not safe_hits:
        return "(no match)"

    ranks = _file_rank(conn, {h[0] for h in safe_hits})
    safe_hits.sort(key=lambda h: (-ranks.get(h[0], (0, 0))[0],
                                  -ranks.get(h[0], (0, 0))[1],
                                  h[0], h[1]))

    home = str(Path.home())
    out: list[str] = []
    if fresh.stale():
        out.append(fresh.line())
    used = est("\n".join(out))
    shown = 0
    for fpath, lineno, text in safe_hits:
        if shown >= max_matches:
            break
        short = "~" + fpath[len(home):] if fpath.startswith(home) else fpath
        snippet = text.strip()
        if len(snippet) > MAX_LINE_CHARS:
            snippet = snippet[: MAX_LINE_CHARS - 1].rstrip() + "…"
        line = f"{short}:{lineno}: {snippet}"
        cost = est(line) + 1
        if shown > 0 and used + cost > budget:
            break
        out.append(line)
        used += cost
        shown += 1

    omitted = len(safe_hits) - shown
    if omitted > 0:
        out.append(f"… {omitted} more matches (raise --budget or narrow --in)")
    return "\n".join(out)
