"""Delta: what changed since a named cursor."""

from __future__ import annotations

from pathlib import Path

from .tokens import est


def _short(p: Path) -> str:
    try:
        home = str(Path.home())
    except RuntimeError:
        home = ""
    s = str(p)
    if home and s.startswith(home):
        return "~" + s[len(home):]
    return s


def set_cursor(conn, name: str, event_id: int) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (f"cursor:{name}", str(event_id)),
    )
    conn.commit()


def get_cursor(conn, name: str) -> int | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (f"cursor:{name}",)).fetchone()
    return int(row["value"]) if row else None


def get_delta(conn, name: str = "default", cap: int = 8) -> str:
    last = get_cursor(conn, name)
    if last is None:
        maximum = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
        set_cursor(conn, name, maximum)
        return ""
    rows = conn.execute(
        "SELECT * FROM events WHERE id > ? ORDER BY id LIMIT 5000", (last,)
    ).fetchall()
    if not rows:
        return ""

    by_dir: dict[str, list[str]] = {}
    apps: list[str] = []
    for r in rows:
        if r["source"] == "app":
            op = "installed" if r["op"] == "install" else "removed"
            apps.append(f"{op}: {Path(r['path']).name}")
            continue
        parent = str(Path(r["path"]).parent)
        by_dir.setdefault(parent, []).append(Path(r["path"]).name)

    lines: list[str] = []
    for d, names in sorted(by_dir.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if len(names) == 1:
            lines.append(f"1 file changed in {_short(Path(d))} ({names[0]})")
        else:
            shown = ", ".join(names[:3])
            more = f", +{len(names) - 3}" if len(names) > 3 else ""
            lines.append(f"{len(names)} files changed in {_short(Path(d))} ({shown}{more})")
    lines.extend(apps)

    if len(lines) > cap:
        total = sum(len(v) for v in by_dir.values())
        lines = [f"{total} changes across {len(by_dir)} folders, {len(apps)} app events"]

    new_last = max(r["id"] for r in rows)
    set_cursor(conn, name, new_last)
    lines.append(f"cursor → {new_last}")
    return "\n".join(lines)
