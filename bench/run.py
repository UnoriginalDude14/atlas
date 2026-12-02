"""Benchmark task loader (v0.1: listing and validation; the model loop is M5)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIRS = [ROOT / "tasks.sample", ROOT / "tasks.local"]
ARMS = ("A", "B", "C", "D")


def _load_one(p: Path) -> dict:
    if p.suffix == ".json":
        return json.loads(p.read_text())
    try:
        import yaml  # optional
    except ImportError as e:
        raise SystemExit(f"{p}: install pyyaml for YAML tasks") from e
    return yaml.safe_load(p.read_text())


def load_tasks() -> list[dict]:
    tasks = []
    for d in DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")) + sorted(d.glob("*.yaml")):
            t = _load_one(p)
            for key in ("id", "prompt", "expected_paths"):
                if key not in t:
                    raise SystemExit(f"{p}: missing '{key}'")
            t["_file"] = str(p)
            tasks.append(t)
    return tasks


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Atlas benchmark runner")
    ap.add_argument("--list", action="store_true", help="list tasks and exit")
    args = ap.parse_args(argv)
    tasks = load_tasks()
    if args.list or not tasks:
        for t in tasks:
            print(f"{t['id']:24s} {t['prompt']}")
        if not tasks:
            print("no tasks found", file=sys.stderr)
        return 0
    print("runner scaffold: the model loop lands with milestone M5 (see bench/README.md)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
