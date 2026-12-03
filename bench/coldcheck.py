"""Cold check: does `atlas find` still return the same files after time passes?

Portable (Linux/macOS/Windows), no network, no model, no API key.

  python bench/coldcheck.py snapshot   # pick 10 indexed files, write a local JSON
  python bench/coldcheck.py verify     # months later: how many are still found?

Snapshot uses the live index; verify shells out to the `atlas` CLI and checks
that the expected path is among the top 5 results.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "coldcheck.local.json"
BLOCK = ("env", "auth", "credential", "secret", "token", "cookie", "key", "login")


def norm(p: str) -> str:
    p = os.path.expanduser(p)
    if p.startswith("~"):
        p = str(Path.home()) + p[1:]
    return os.path.normcase(os.path.abspath(p))


def snapshot() -> None:
    from atlas.config import data_path

    db = data_path()
    if not db.exists():
        sys.exit(f"no index at {db} — run `atlas index` first")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """SELECT f.name, d.path FROM files f JOIN dirs d ON d.id = f.dir_id
           WHERE length(f.name) >= 6
             AND f.name IN (SELECT name FROM files GROUP BY name HAVING COUNT(*) = 1)
           ORDER BY RANDOM() LIMIT 60"""
    ).fetchall()
    picked = []
    for r in rows:
        if any(b in r["name"].lower() for b in BLOCK):
            continue
        if "/." in r["path"] or "/Applications/" in r["path"]:
            continue
        if any(x in r["path"] for x in ("/site-packages/", "/venvs/", "/drive_c/")):
            continue
        picked.append({"name": r["name"], "path": f"{r['path']}/{r['name']}"})
        if len(picked) == 10:
            break
    STATE.write_text(json.dumps({"created": __import__("time").strftime("%Y-%m-%d"),
                                 "files": picked}, indent=2))
    print(f"snapshot: {len(picked)} files -> {STATE}")
    for p in picked:
        print("  " + p["path"])


def verify() -> None:
    if not STATE.exists():
        sys.exit(f"no snapshot at {STATE} — run `snapshot` first")
    atlas = shutil.which("atlas")
    if not atlas:
        sys.exit("`atlas` not on PATH — use the same environment as the install")
    files = json.loads(STATE.read_text())["files"]
    hits = 0
    for f in files:
        out = subprocess.run(
            [atlas, "find", f["name"], "--limit", "5", "--no-explain", "--quiet"],
            capture_output=True, text=True, timeout=60,
        ).stdout
        found = [ln.split("  ")[0].strip() for ln in out.splitlines() if ln.strip()]
        ok = any(norm(x) == norm(f["path"]) for x in found)
        hits += int(ok)
        print(("OK  " if ok else "MISS") + f"  {f['path']}")
        if not ok:
            print("      got: " + (", ".join(found[:3]) or "(nothing)"))
    print(f"\n{hits}/{len(files)} still found in the top 5")
    print("snapshot date: " + json.loads(STATE.read_text()).get("created", "?"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["snapshot", "verify"])
    a = ap.parse_args()
    snapshot() if a.action == "snapshot" else verify()
