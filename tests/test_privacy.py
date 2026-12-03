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
    init(p)
    assert (p.stat().st_mode & 0o777) == 0o600
    assert (p.parent.stat().st_mode & 0o777) == 0o700
