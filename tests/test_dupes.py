from atlas import dupes as dmod
from atlas import reconcile as rmod
from atlas.db import init

CFG = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": []}}


def _tree(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "proj"
    (root / "sub").mkdir(parents=True)
    (root / "a.bin").write_bytes(b"same-bytes")
    (root / "sub" / "b.bin").write_bytes(b"same-bytes")
    (root / "sub" / "c.bin").write_bytes(b"diff-bytes")  # same size, other content
    rmod.reconcile(conn, CFG, [root])
    return conn, root


def test_dupes_groups_identical_content(tmp_path):
    conn, _ = _tree(tmp_path)
    res = dmod.find_dupes(conn, CFG)
    assert res["total_sets"] == 1
    group = res["groups"][0]
    assert len(group["files"]) == 2
    assert group["wasted"] == 10
    assert res["hashed"] == 3  # all three collisions hashed once


def test_dupes_cache_avoids_rehash(tmp_path):
    conn, _ = _tree(tmp_path)
    dmod.find_dupes(conn, CFG)
    second = dmod.find_dupes(conn, CFG)
    assert second["hashed"] == 0
