import os

from atlas import find as findmod
from atlas import reconcile as rmod
from atlas.db import init

CFG = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": []}}


def _count(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]


def test_reconcile_add_change_delete(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "tree"
    root.mkdir()
    f = root / "a.txt"
    f.write_text("hello")

    r = rmod.reconcile(conn, CFG, [root])
    assert r["added"] == 1 and r["changed"] == 0 and r["deleted"] == 0
    assert _count(conn) == 1

    f.write_text("hello world")
    r = rmod.reconcile(conn, CFG, [root])
    assert r["changed"] == 1
    assert conn.execute("SELECT summary FROM files").fetchone()[0] is None

    (root / "b.md").write_text("x")
    r = rmod.reconcile(conn, CFG, [root])
    assert r["added"] == 1

    (root / "b.md").unlink()
    r = rmod.reconcile(conn, CFG, [root])
    assert r["deleted"] == 1
    assert _count(conn) == 1

    events = conn.execute("SELECT op, path FROM events ORDER BY id").fetchall()
    assert [e["op"] for e in events] == ["create", "write", "create", "delete"]
    assert any(x["name"] == "a.txt" for x in findmod.find(conn, "a.txt"))


def test_reconcile_detects_same_size_same_second(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "tree"
    root.mkdir()
    f = root / "a.txt"
    f.write_text("AAAA")
    rmod.reconcile(conn, CFG, [root])
    st = f.stat()
    f.write_text("BBBB")  # same size
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns + 1))  # same second
    r = rmod.reconcile(conn, CFG, [root])
    assert r["changed"] == 1


def test_reconcile_scoped_never_deletes_outside(tmp_path):
    conn = init(tmp_path / "store.db")
    tree = tmp_path / "tree"
    sub = tree / "p"
    sub.mkdir(parents=True)
    (sub / "x.txt").write_text("1")
    (tree / "y.txt").write_text("2")
    rmod.reconcile(conn, CFG, [tree])
    assert _count(conn) == 2

    r = rmod.reconcile(conn, CFG, [sub])
    assert r["deleted"] == 0
    assert _count(conn) == 2
