"""Token benchmark: real API calls, real billed prompt tokens, two arms.

Arm A: naive shell (find/ls/rg/head). Arm C: atlas map/find/peek first.
Each task runs a small tool loop against MiMo; usage.prompt_tokens is summed
over every call, which is what the provider actually bills (context is re-sent).

Usage:
  uv run python bench/tokenrun.py --arm a --tasks 1,2,3
  uv run python bench/tokenrun.py --arm c
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

SERIES = Path.home() / ".hermes/cache/scratch/atlas-series-2026-12-03.json"
OUT = Path(__file__).resolve().parent / "tokens.local"
ENV = Path.home() / ".hermes/.env"
FORBIDDEN = re.compile(
    r"\b(rm|sudo|ssh|scp|curl|wget|cat|less|more|nano|vim|mv|cp|chmod|chown)\b"
    r"|atlas-series|atlas-blind|tasks\.local|>\s*/|>>"
)

SYSTEM = {
    "a": (
        "You are a Linux assistant. You have one tool: terminal, which runs a "
        "shell command and returns stdout+stderr. Find the answer on the machine. "
        "For content search use `rg -l -F '<text>' <dir>`. Do not guess. When "
        "you know it, reply with the answer only, one line."
    ),
    "c": (
        "You are a Linux assistant. You have one tool: terminal, which runs a "
        "shell command and returns stdout+stderr. The `atlas` CLI is installed: "
        "`atlas brief <dir>` (one-call briefing: files, docs, entry points, "
        "layout, git, recent), "
        "`atlas find <query> --limit 5 --explain --quiet`, `atlas map <dir> "
        "--budget 250 --quiet`, `atlas peek <path>`. Prefer atlas to orient; it "
        "indexes names, structure and one-line summaries but not contents. For "
        "content search use `rg -l -F '<text>' <dir>`. Do not guess. When "
        "you know it, reply with the answer only, one line."
    ),
}

TOOLS = [{
    "type": "function",
    "function": {
        "name": "terminal",
        "description": "Run one shell command, return stdout+stderr (truncated).",
        "parameters": {
            "type": "object",
            "properties": {"command": {"type": "string"}},
            "required": ["command"],
        },
    },
}]


def load_env() -> tuple[str, str]:
    key = os.environ.get("XIAOMI_API_KEY")
    base = os.environ.get("XIAOMI_BASE_URL", "https://token-plan-sgp.xiaomimimo.com/v1")
    if not key and ENV.exists():
        for line in ENV.read_text().splitlines():
            if line.startswith("XIAOMI_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"')
            elif line.startswith("XIAOMI_BASE_URL="):
                base = line.split("=", 1)[1].strip().strip('"')
    if not key:
        sys.exit("XIAOMI_API_KEY missing")
    return key, base.rstrip("/")


def call(key: str, base: str, messages: list, model: str) -> dict:
    body = json.dumps({
        "model": model, "messages": messages, "tools": TOOLS,
        "tool_choice": "auto", "temperature": 0, "max_tokens": 300,
    }).encode()
    req = urllib.request.Request(
        base + "/chat/completions", data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def run_cmd(cmd: str) -> str:
    if FORBIDDEN.search(cmd):
        return "ERROR: command refused by the benchmark guard (use read-only tools)"
    try:
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=45)
        out = (p.stdout + p.stderr)[:6000]
        return out or "(no output)"
    except subprocess.TimeoutExpired:
        return "ERROR: timeout"


def _trap_items(text: str) -> set[str]:
    out = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"^[-*]\s*`?([^`—:]+?)`?\s*(?:—|:|\b—|$)", line)
        if m:
            out.append(m.group(1).strip().strip("`").lower())
    if not out:
        tail = text.split(":")[-1]
        out = [x.strip().strip("`").lower() for x in tail.split(",") if x.strip()]
    clean = {re.sub(r"\s*\(.*?\)\s*$", "", o).strip() for o in out}
    return {o for o in clean if o}


def grade(task: dict, answer: str) -> bool:
    a = answer.strip().strip("`").strip().rstrip("/")
    if task["type"] == "brief":
        low = a.lower()
        return all(x.lower() in low for x in task["expect"])
    truth = task["truth"]
    if task["type"] == "structure":
        m = re.search(r"(\d[\d,]*)\s*(?:files?|fichiers?)", a, re.I)
        if m:
            got = m.group(1).replace(",", "")
        else:
            nums = re.findall(r"\d[\d,]*", a)
            got = nums[-1].replace(",", "") if nums else ""
        return got == truth
    if task["type"] == "trap":
        return _trap_items(answer) == {x.strip().lower() for x in truth.split(",")}
    m = re.search(r"/home/\S+", a)
    return (m.group(0).rstrip(".,)`") if m else a) == truth


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices=["a", "c"], required=True)
    ap.add_argument("--model", default="mimo-v2.6-pro")
    ap.add_argument("--series", default=str(SERIES))
    ap.add_argument("--tasks", default="")
    ap.add_argument("--max-iters", type=int, default=6)
    args = ap.parse_args()

    key, base = load_env()
    series = json.loads(Path(args.series).read_text())["tasks"]
    wanted = {int(x) for x in args.tasks.split(",") if x.strip()} if args.tasks else None
    tasks = [t for t in series if not t.get("void") and (wanted is None or t["id"] in wanted)]

    OUT.mkdir(parents=True, exist_ok=True)
    results = []
    for t in tasks:
        msgs = [{"role": "system", "content": SYSTEM[args.arm]},
                {"role": "user", "content": t["prompt"]}]
        tin = tout = 0
        n = 0
        answer = ""
        for _ in range(args.max_iters):
            n += 1
            try:
                r = call(key, base, msgs, args.model)
            except Exception as exc:  # noqa: BLE001
                answer = f"API ERROR: {exc}"
                break
            u = r.get("usage") or {}
            tin += int(u.get("prompt_tokens") or 0)
            tout += int(u.get("completion_tokens") or 0)
            m = r["choices"][0]["message"]
            calls = m.get("tool_calls") or []
            if not calls:
                answer = (m.get("content") or "").strip()
                break
            msgs.append({"role": "assistant", "content": m.get("content"), "tool_calls": calls})
            for c in calls:
                fn = c["function"]
                cmd = json.loads(fn.get("arguments") or "{}").get("command", "")
                out = run_cmd(cmd)
                msgs.append({"role": "tool", "tool_call_id": c["id"], "content": out})
                print(f"  [{t['id']}] $ {cmd[:110]}\n      -> {out[:120].replace(chr(10), ' | ')}")

        ok = grade(t, answer)
        results.append({"id": t["id"], "type": t["type"], "calls": n,
                        "prompt_tokens": tin, "completion_tokens": tout,
                        "ok": ok, "answer": answer[:2000]})
        print(f"[{t['id']}] {args.arm} tokens_in={tin} calls={n} ok={ok} :: {answer[:90]}")

    stamp = time.strftime("%Y%m%dT%H%M%S")
    path = OUT / f"{args.arm}-{stamp}.json"
    path.write_text(json.dumps({"arm": args.arm, "model": args.model,
                                "at": stamp, "results": results}, indent=2))
    total = sum(r["prompt_tokens"] for r in results)
    print(f"\n{args.arm}: {total} input tokens · {sum(r['calls'] for r in results)} calls "
          f"· {sum(r['ok'] for r in results)}/{len(results)} correct · {path}")


if __name__ == "__main__":
    main()
