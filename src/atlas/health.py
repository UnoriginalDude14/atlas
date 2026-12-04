"""Guard-rail for the burst: did the last reconcile stay within budget?

The watcher disaster (130 % of a core for 22 h) happened because nothing was
watching the watcher. This is the cheap answer: reconcile records one JSON
line, `atlas health` judges it, a timer runs the judgement hourly.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import config as cfgmod

MAX_SECONDS = 30.0
MAX_RSS_MB = 300.0
MAX_AGE_H = 4.0
MAX_WALL = 90.0


def record(seconds: float, cpu_seconds: float, result: dict) -> None:
    """Store the last burst so `atlas health` can judge drift."""
    rss = 0.0
    try:
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    except ImportError:
        pass
    payload = {
        "ts": int(time.time()), "seconds": round(seconds, 2),
        "cpu_seconds": round(cpu_seconds, 2), "maxrss_mb": round(rss, 1),
        **{k: result.get(k) for k in ("walked", "added", "changed", "deleted")},
    }
    p = Path(str(cfgmod.data_path()) + ".health.json")
    try:
        p.write_text(json.dumps(payload))
        os.chmod(p, 0o600)
    except OSError:
        pass


def health(max_seconds: float = MAX_SECONDS, max_rss: float = MAX_RSS_MB,
           max_age_h: float = MAX_AGE_H) -> tuple[bool, str]:
    p = Path(str(cfgmod.data_path()) + ".health.json")
    if not p.is_file():
        return True, "no burst recorded yet (timer has not run)"
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return False, "health record unreadable — rerun `atlas reconcile`"

    age = (time.time() - float(d.get("ts") or 0)) / 3600
    cpu = float(d.get("cpu_seconds") or 0)
    wall = float(d.get("seconds") or 0)
    rss = float(d.get("maxrss_mb") or 0)

    summary = (f"last burst: {cpu:.1f}s cpu, {wall:.1f}s wall, {rss:.0f} MB, "
               f"{d.get('walked', 0)} files, {d.get('changed', 0)} changed, "
               f"{age:.1f}h ago")
    problems = []
    if age > max_age_h:
        problems.append(f"stale ({age:.1f}h > {max_age_h:.0f}h): is the timer running?")
    if cpu > max_seconds:
        problems.append(f"cpu {cpu:.1f}s > {max_seconds:.0f}s")
    if wall > MAX_WALL:
        problems.append(f"wall {wall:.0f}s > {MAX_WALL:.0f}s (CPUQuota throttling?)")
    if rss > max_rss:
        problems.append(f"rss {rss:.0f} MB > {max_rss:.0f} MB")
    if problems:
        return False, "ALERTE — " + "; ".join(problems) + " · " + summary
    return True, "OK — " + summary
