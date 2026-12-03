from atlas import peek as peekmod
from atlas.db import init

CFG = {"deny": {"paths": []}, "exclude": {"dirs": [], "globs": []}}


def test_peek_refuses_symlink(tmp_path):
    conn = init(tmp_path / "a.db")
    target = tmp_path / "real.txt"
    target.write_text("DUMMY-SECRET-MARKER")
    link = tmp_path / "note.md"
    link.symlink_to(target)

    out = peekmod.peek(str(link), conn=conn, cfg=CFG)
    assert "refused" in out
    assert "DUMMY" not in out
    row = conn.execute("SELECT action, rule FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    assert row["action"] == "refused"
    assert row["rule"] == "symlink"


def test_peek_still_reads_regular_file(tmp_path):
    conn = init(tmp_path / "a.db")
    f = tmp_path / "notes.md"
    f.write_text("# Hello\nbody\n")
    out = peekmod.peek(str(f), conn=conn, cfg=CFG)
    assert "Hello" in out
