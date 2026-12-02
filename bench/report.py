"""Aggregate bench/runs/**/*.json into a per-arm table."""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def main() -> int:
    files = sorted((ROOT / "runs").glob("**/*.json"))
    if not files:
        print("no runs yet — see bench/README.md")
        return 0
    by_arm: dict[str, list[dict]] = defaultdict(list)
    for f in files:
        r = json.loads(f.read_text())
        by_arm[r.get("arm", "?")].append(r)
    print(f"{'arm':4} {'runs':>5} {'in tok':>9} {'out tok':>8} {'acc':>6} {'calls':>6}")
    for arm, rows in sorted(by_arm.items()):
        n = len(rows)
        tin = statistics.mean(r.get("input_tokens", 0) for r in rows)
        tout = statistics.mean(r.get("output_tokens", 0) for r in rows)
        acc = sum(1 for r in rows if r.get("correct")) / n
        calls = statistics.mean(r.get("tool_calls", 0) for r in rows)
        print(f"{arm:4} {n:5d} {tin:9.0f} {tout:8.0f} {acc:6.0%} {calls:6.1f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
