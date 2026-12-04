import os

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
    alloc = conn.execute(
        "SELECT alloc_bytes FROM files WHERE name = 'a.bin'").fetchone()[0]
    assert group["wasted"] == alloc


def test_dupes_hardlinks_are_not_copies(tmp_path):
    from atlas.db import init
    conn = init(tmp_path / "b.db")
    root = tmp_path / "links"
    root.mkdir()
    (root / "a.bin").write_bytes(b"same")
    os.link(root / "a.bin", root / "b.bin")
    rmod.reconcile(conn, CFG, [root])
    res = dmod.find_dupes(conn, CFG)
    assert res["total_sets"] == 0


def test_dupes_cache_avoids_rehash(tmp_path):
    conn, _ = _tree(tmp_path)
    dmod.find_dupes(conn, CFG)
    second = dmod.find_dupes(conn, CFG)
    assert second["hashed"] == 0
