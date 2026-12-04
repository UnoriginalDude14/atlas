from atlas import peek
from atlas import reconcile as rmod
from atlas.db import init

CFG = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": []}}


def test_peek_stores_summary_hash_not_content_hash(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "proj"
    root.mkdir()
    f = root / "notes.md"
    f.write_text("# Notes\n\nthe content\n")
    rmod.reconcile(conn, CFG, [root])
    peek.peek(str(f), conn=conn, cfg=CFG)
    row = conn.execute(
        "SELECT summary, summary_hash, content_hash FROM files WHERE name = 'notes.md'"
    ).fetchone()
    assert row["summary"]
    assert row["summary_hash"] and len(row["summary_hash"]) == 16
    assert row["content_hash"] is None
