import os
import time

from atlas import dirs as dmod
from atlas import reconcile as rmod
from atlas import summarize as smod
from atlas.db import init

CFG = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": []}}


def _tree(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "proj"
    (root / "old").mkdir(parents=True)
    (root / "a.txt").write_text("x")
    (root / "old" / "b.bak").write_text("junk")
    old = time.time() - 400 * 86400
    os.utime(root / "old" / "b.bak", (old, old))
    rmod.reconcile(conn, CFG, [root])
    return conn, root


def test_dirs_junk_and_stale(tmp_path):
    conn, root = _tree(tmp_path)
    out = dmod.render(conn, root, "junk")
    assert "junk-name candidates" in out and "old/" in out
    out = dmod.render(conn, root, "stale", days=365)
    assert "old/" in out


def test_dirs_empty(tmp_path):
    conn, root = _tree(tmp_path)
    (root / "gone").mkdir()
    (root / "gone" / "x.txt").write_text("x")
    rmod.reconcile(conn, CFG, [root])
    (root / "gone" / "x.txt").unlink()
    rmod.reconcile(conn, CFG, [root])
    out = dmod.render(conn, root, "empty")
    assert "gone/" in out


def test_dirs_summary_invalidated_on_doc_change(tmp_path):
    conn, root = _tree(tmp_path)
    readme = root / "old" / "README.md"
    readme.write_text("# Old stuff\n\nArchived experiments.\n")
    rmod.reconcile(conn, CFG, [root])
    smod.dirs_summary(conn, CFG, str(root), 10)
    did = conn.execute("SELECT id FROM dirs WHERE path = ?",
                       (str(root / "old"),)).fetchone()[0]
    assert conn.execute("SELECT summary FROM dirs WHERE id = ?", (did,)).fetchone()[0]
    readme.write_text("# Old stuff\n\nRewritten chapter.\n")
    rmod.reconcile(conn, CFG, [root])
    assert conn.execute("SELECT summary FROM dirs WHERE id = ?", (did,)).fetchone()[0] is None


def test_dirs_summary_and_brief(tmp_path):
    conn, root = _tree(tmp_path)
    (root / "old" / "README.md").write_text("# Old stuff\n\nArchived experiments.\n")
    rmod.reconcile(conn, CFG, [root])
    n = smod.dirs_summary(conn, CFG, str(root), 10)
    assert n >= 1
    from atlas import brief as bmod
    out = bmod.brief(conn, root, cfg=CFG)
    assert "Old stuff" in out
