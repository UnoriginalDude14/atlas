from atlas import find as findmod
from atlas import peek as peekmod
from atlas import summarize
from atlas.db import init


def test_one_line_markdown(tmp_path):
    p = tmp_path / "a.md"
    p.write_text("# Titre lisible\ncorps\n")
    assert summarize.one_line(p) == "Titre lisible"


def test_one_line_secret_is_none(tmp_path):
    p = tmp_path / ".env"
    p.write_text("X=1\n")
    assert summarize.one_line(p) is None


def test_one_line_binary(tmp_path):
    p = tmp_path / "x.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
    s = summarize.one_line(p)
    assert s and s.startswith("PNG · ")


def test_peek_stores_summary_and_hash(tmp_path):
    conn = init(tmp_path / "a.db")
    d = tmp_path / "proj"
    d.mkdir()
    f = d / "notes.md"
    f.write_text("# Hello\nbody\n")
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'proj', 1) RETURNING id",
        (str(d),),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'notes.md', 'md', 12, 1)",
        (did,),
    )
    conn.commit()
    peekmod.peek(str(f), conn=conn, cfg={"deny": {"paths": []}})
    row = conn.execute("SELECT summary, summary_hash, content_hash FROM files WHERE name = 'notes.md'").fetchone()
    assert row["summary"] == "Hello"
    assert row["summary_hash"]
    assert row["content_hash"] is None


def test_find_explain_shows_summary(tmp_path):
    conn = init(tmp_path / "a.db")
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'p', 1) RETURNING id",
        (str(tmp_path),),
    ).fetchone()[0]
    fid = conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime, summary) "
        "VALUES (?, 'rapport.md', 'md', 1, 1, 'Budget 2027') RETURNING id",
        (did,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files_fts(rowid, name, path) VALUES (?, 'rapport.md', ?)",
        (fid, str(tmp_path) + "/rapport.md"),
    )
    out = findmod.format_results(findmod.find(conn, "rapport"), explain=True)
    assert "— Budget 2027" in out
