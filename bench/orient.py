"""Orientation benchmark: Atlas vs a naive walk.

Answers two questions with numbers:
  1. a precise filename anywhere under ~  -> atlas find vs `find ~ -iname`
  2. orienting in a codebase              -> atlas map tokens/usefulness
Content search is measured separately: Atlas indexes names, not contents, so
the honest flow is find/map first, then rg inside the right subtree.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

HOME = Path.home()

TASKS = [
    ("trello_setup.py", "cally/AI/ECOLE/Efrei/projets fils rouge/scripts/trello_setup.py"),
    ("atlas.example.toml", "cally/AI/PROJETS/atlas/atlas.example.toml"),
    ("cahier-des-charges.md", "cally/AI/PROJETS/Games/PACT/cahier-des-charges.md"),
    ("profil-uriel-export-openai.md", "cally/AI/AGENT/profil-uriel-export-openai.md"),
    ("schema.prisma", "cally/AI/PROJETS/Aegis/prisma/schema.prisma"),
]

MAPS = [
    "cally/AI/PROJETS/Aegis",
    "cally/AI/PROJETS/Games/PACT",
]


def run(cmd: list[str], timeout: int = 180):
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return (time.perf_counter() - t0) * 1000, r


def norm(p: str) -> str:
    return str(HOME / p[2:]) if p.startswith("~/") else p


def main() -> None:
    print(f"{'query':32} {'atlas':>8} {'hit@5':>6} {'find ~':>9} {'hits':>6}")
    for q, expected in TASKS:
        ta, ra = run(["atlas", "find", q, "--limit", "5", "--quiet"])
        paths = [norm(line.rsplit("  ", 1)[0].strip())
                 for line in ra.stdout.splitlines() if line.strip()]
        hit = any(p == str(HOME / expected) for p in paths)
        tn, rn = run(["find", str(HOME), "-iname", f"*{q}*", "-type", "f"], timeout=180)
        n = len([l for l in rn.stdout.splitlines() if l.strip()])
        print(f"{q:32} {ta:7.0f}ms {'yes' if hit else 'NO':>6} {tn:8.0f}ms {n:6}")

    for rel in MAPS:
        path = str(HOME / rel)
        tm, rm = run(["atlas", "map", path, "--budget", "250", "--quiet"])
        text = rm.stdout.strip()
        tokens = max(1, len(text) // 4)
        print(f"\nmap {rel} · {tm:.0f}ms · ~{tokens} tokens · {len(text.splitlines())} lines")
        print(text)
        print()

    # Content: Atlas cannot do it; measure scoping vs whole-home rg.
    th, rh = run(["rg", "-l", "DeepSeek", str(HOME)], timeout=300)
    tp, rp = run(["rg", "-l", "DeepSeek", str(HOME / "cally/AI/PROJETS/Aegis"),
                  "--glob", "!node_modules"], timeout=120)
    print(f"content 'DeepSeek': rg ~ {th:.0f}ms ({len(rh.stdout.splitlines())} files) · "
          f"rg Aegis {tp:.0f}ms ({len(rp.stdout.splitlines())} files)")


if __name__ == "__main__":
    main()
