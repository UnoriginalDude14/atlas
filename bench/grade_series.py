"""Grade frozen-series answers against the truth recorded before the run."""

from __future__ import annotations

import json
import sys
from pathlib import Path

HOME = str(Path.home())
ROOT = Path(__file__).resolve().parent
SERIES = json.loads((ROOT / "tasks.local/series.json").read_text())["tasks"]
TRUTH = {t["id"]: t["truth"] for t in SERIES}
KIND = {t["id"]: t["type"] for t in SERIES}


def norm(answer: str) -> str:
    a = answer.strip().strip("`").strip()
    if a.startswith("~"):
        a = HOME + a[1:]
    return a.strip().rstrip("/")


def grade(path: str) -> tuple[int, list[tuple]]:
    data = json.loads(Path(path).read_text())
    rows = []
    ok = 0
    for item in data["answers"]:
        i = item["id"]
        ans = norm(item["answer"])
        if KIND[i] == "structure":
            token = ans.split()[0].strip(".") if ans.split() else ""
            good = token == TRUTH[i]
        else:
            good = ans == TRUTH[i]
        ok += int(good)
        rows.append((i, KIND[i], "OK" if good else "NO", ans[:80], TRUTH[i][:80]))
    return ok, rows


if __name__ == "__main__":
    for p in sys.argv[1:]:
        ok, rows = grade(p)
        print(f"\n{p}: {ok}/{len(rows)}")
        for r in rows:
            print(f"  {r[0]:2} {r[1]:9} {r[2]:2}  got={r[3]!r}  truth={r[4]!r}")
