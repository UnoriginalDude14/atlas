"""How old is the index? Every surface must be able to say it.

The trust bug: `map` showed deleted directories as "hot" because nothing had
reconciled since the deletion, and nothing in the output said so. Silence is the
bug; a timestamp is the fix.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import config as cfgmod

STALE_AFTER = 2 * 3600  # timer is 90 min; 2 h means it missed a beat


def age_seconds() -> float | None:
    p = Path(str(cfgmod.data_path()) + ".health.json")
    try:
        ts = float(json.loads(p.read_text()).get("ts") or 0)
    except (OSError, ValueError):
        return None
    return max(0.0, time.time() - ts) if ts else None


def human_age(s: float) -> str:
    if s < 90:
        return f"{int(s)}s"
    if s < 5400:
        return f"{int(s // 60)} min"
    if s < 172800:
        return f"{s / 3600:.1f} h"
    return f"{s / 86400:.1f} d"


def line() -> str:
    age = age_seconds()
    if age is None:
        return "⚠ index age unknown — run `atlas reconcile`"
    if age > STALE_AFTER:
        return f"⚠ index is {human_age(age)} old — run `atlas reconcile`"
    return f"index: {human_age(age)} ago"


def stale() -> bool:
    age = age_seconds()
    return age is None or age > STALE_AFTER
