"""Freeze a blind task series from the index. Truth is computed before any agent runs.

Selection is mechanical: random project dirs, unique filenames, unique summaries.
Nothing here is chosen because an earlier conversation knew the answer.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
from pathlib import Path

HOME = Path.home()
DB = HOME / ".local/share/atlas/atlas.db"
OUT = Path(__file__).resolve().parent / "tasks.local" / "series.json"
RNG = random.Random(20261202)

EX = {"node_modules", ".git", ".next", ".venv", "venv", "dist", "build",
      "__pycache__", ".cache", "target", "ckpt"}
BLOCK = ("env", "auth", "credential", "secret", "token", "cookie", "key", "login")


def truth_count(root: Path) -> int:
    n = 0
    for _, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EX and not d.startswith(".")]
        n += len(filenames)
    return n


def atlas_count(conn, root: Path) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM files f JOIN dirs d ON d.id = f.dir_id "
        "WHERE d.path = ? OR d.path LIKE ?",
        (str(root), str(root) + "/%"),
    ).fetchone()[0]


def main() -> None:
    global OUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=20261202)
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args()
    RNG.seed(args.seed)
    OUT = Path(args.out)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    base = HOME / "cally/AI/PROJETS"

    dirs = conn.execute(
        "SELECT path FROM dirs WHERE path LIKE ? AND file_count >= 8",
        (str(base) + "%",),
    ).fetchall()
    cand = sorted({r["path"] for r in dirs
                   if not any(p in EX for p in Path(r["path"]).parts)
                   and len(Path(r["path"]).parts) - len(base.parts) <= 3})
    # Blind selection: no Atlas-agreement filter. The truth is the explicit
    # exclusion rule, even when Atlas' own count differs (it also hides secrets).
    cand = [p for p in cand if truth_count(Path(p)) >= 5]
    structure = RNG.sample(cand, 4)

    rows = conn.execute(
        """SELECT f.name, d.path FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE length(f.name) >= 9 AND d.path LIKE ?""",
        (str(HOME / "cally/AI") + "%",),
    ).fetchall()
    by_name: dict[str, list[str]] = {}
    for r in rows:
        by_name.setdefault(r["name"], []).append(r["path"])
    names = sorted(n for n, ps in by_name.items()
                   if len(ps) == 1
                   and not any(b in n.lower() for b in BLOCK)
                   and "/venvs/" not in ps[0] and "site-packages" not in ps[0]
                   and "/." not in ps[0][len(str(HOME)):])
    locate = RNG.sample(names, 3)

    rows = conn.execute(
        """SELECT f.name, d.path, f.summary FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE f.summary IS NOT NULL AND length(f.summary) BETWEEN 25 AND 80
             AND d.path LIKE ?""",
        (str(HOME / "cally/AI") + "%",),
    ).fetchall()
    by_sum: dict[str, list[tuple[str, str]]] = {}
    for r in rows:
        s = r["summary"]
        if " " not in s or "[" in s or "]" in s or "\n" in s:
            continue
        by_sum.setdefault(s, []).append((r["path"], r["name"]))
    sums = sorted(s for s, ps in by_sum.items() if len(ps) == 1)
    content = RNG.sample(sums, 3)

    tasks = []
    for p in structure:
        tasks.append({
            "type": "structure",
            "prompt": f"For the directory {p}, how many files does it contain, excluding "
                      "dependencies and build artifacts (node_modules, .git, .next, .venv, "
                      "dist, build, __pycache__)? Reply with the number only.",
            "truth": str(truth_count(Path(p))),
        })
    for n in locate:
        tasks.append({
            "type": "locate",
            "prompt": f"Find the absolute path of the file named '{n}' anywhere under {HOME}. "
                      "Reply with the path only.",
            "truth": str(HOME / by_name[n][0] / n),
        })
    for s in content:
        d, n = by_sum[s][0]
        # The summary is stripped of Markdown markers, so it is NOT the literal
        # first line. Read the file: the prompt must quote text that exists.
        try:
            raw = (Path(d) / n).read_bytes()[:600].decode("utf-8", "ignore")
            line = next((x.strip() for x in raw.splitlines() if x.strip()), "")
        except OSError:
            line = ""
        if not line:
            continue
        tasks.append({
            "type": "content",
            "prompt": f"A file under {HOME} has a first line starting with: {line!r}. "
                      "Give its absolute path. Reply with the path only.",
            "truth": str(Path(d) / n),
        })

    RNG.shuffle(tasks)
    for i, t in enumerate(tasks, 1):
        t["id"] = i

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"seed": 20261202, "tasks": tasks}, indent=2))
    for t in tasks:
        print(f"{t['id']:2}  {t['type']:9}  truth={t['truth']}")
        print(f"    {t['prompt'][:110]}")
    print(f"\n{len(tasks)} tasks frozen in {OUT}")


if __name__ == "__main__":
    main()
