from pathlib import Path

from atlas import config as cfgmod
from atlas.db import init


def test_filters_expands_deny_paths():
    cfg = {"deny": {"paths": ["~/.ssh", "~/.gnupg"]},
           "exclude": {"dirs": [], "globs": []}}
    _, denied = cfgmod.filters(cfg)
    assert denied(Path.home() / ".ssh" / "id_ed25519")
    assert denied(Path.home() / ".gnupg" / "private-keys-v1.d" / "x.key")
    assert not denied(Path.home() / "notes" / "todo.md")


def test_db_is_private(tmp_path):
    p = tmp_path / "store" / "a.db"
    conn = init(p)
    conn.execute("INSERT INTO events(ts, source, op, path) VALUES (1, 'fs', 'write', '/x')")
    conn.commit()
    assert (p.stat().st_mode & 0o777) == 0o600
    assert (p.parent.stat().st_mode & 0o777) == 0o700
    for side in (p.parent / (p.name + "-wal"), p.parent / (p.name + "-shm")):
        if side.exists():
            assert (side.stat().st_mode & 0o777) == 0o600


def test_reconcile_lock_is_exclusive(tmp_path, monkeypatch):
    from atlas import reconcile as rmod
    monkeypatch.setattr(rmod.cfgmod, "data_path", lambda: tmp_path / "a.db")
    first = rmod._acquire_lock()
    assert first is not None
    assert rmod._acquire_lock() is None
    first.close()
