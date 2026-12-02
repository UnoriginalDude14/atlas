from atlas import config as cfgmod


def test_excluded_dir_name():
    cfg = {"exclude": {"dirs": ["node_modules"], "globs": []}, "deny": {"paths": []}}
    assert cfgmod.is_excluded(cfg, "/x/node_modules")
    assert not cfgmod.is_excluded(cfg, "/x/src")


def test_excluded_glob():
    cfg = {"exclude": {"dirs": [], "globs": ["*.tmp"]}, "deny": {"paths": []}}
    assert cfgmod.is_excluded(cfg, "/x/a.tmp")
    assert not cfgmod.is_excluded(cfg, "/x/a.txt")


def test_deny_prefix():
    cfg = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": [str(cfgmod.Path.home() / ".ssh")]}}
    assert cfgmod.is_denied(cfg, str(cfgmod.Path.home() / ".ssh" / "id_ed25519"))
    assert not cfgmod.is_denied(cfg, str(cfgmod.Path.home() / ".ssh-notes"))
