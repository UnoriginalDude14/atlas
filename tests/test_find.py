import pytest

from atlas import find as findmod
from atlas import peek as peekmod
from atlas.db import init


@pytest.fixture
def conn(tmp_path):
    return init(tmp_path / "a.db")


def _insert(conn, dir_path, name, ext="", mtime=1):
    row = conn.execute("SELECT id FROM dirs WHERE path = ?", (str(dir_path),)).fetchone()
    if row is None:
        did = conn.execute(
            "INSERT INTO dirs(path, name, depth) VALUES (?, ?, 1) RETURNING id",
            (str(dir_path), dir_path.name or "root"),
        ).fetchone()[0]
    else:
        did = row[0]
    fid = conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, ?, ?, 5, ?) RETURNING id",
        (did, name, ext, mtime),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files_fts(rowid, name, path) VALUES (?, ?, ?)",
        (fid, name, f"{dir_path}/{name}"),
    )
    return did, fid


def test_find_returns_indexed_name(conn, tmp_path):
    _insert(conn, tmp_path, "facture_mars.pdf", "pdf")
    out = findmod.find(conn, "facture", limit=5)
    assert out and out[0]["name"] == "facture_mars.pdf"


def test_find_empty(conn):
    assert findmod.find(conn, "nothing-here") == []


def test_format_explains_by_default():
    results = [{"path": "/home/x", "name": "a.md", "confidence": 0.9,
                "summary": "Budget 2027"}]
    assert "— Budget 2027" in findmod.format_results(results)
    assert "Budget" not in findmod.format_results(results, explain=False)


def test_find_in_path_not_truncated_by_global_limit(conn, tmp_path):
    other = tmp_path / "noise"
    target = tmp_path / "target"
    for i in range(340):
        _insert(conn, other / f"d{i}", "index.ts", "ts", mtime=100 + i)
    _insert(conn, target, "index.ts", "ts", mtime=1)
    conn.commit()

    out = findmod.find(conn, "index", in_path=str(target), limit=5)
    assert len(out) == 1
    assert out[0]["path"] == str(target)


def test_find_ext_not_truncated_by_global_limit(conn, tmp_path):
    for i in range(340):
        _insert(conn, tmp_path / f"d{i}", f"notes_{i}.txt", "txt", mtime=100 + i)
    _insert(conn, tmp_path / "code", "notes_main.py", "py", mtime=1)
    conn.commit()

    out = findmod.find(conn, "notes", ext="py", limit=5)
    assert len(out) == 1
    assert out[0]["name"] == "notes_main.py"


def test_peek_bumps_frecency_and_ranks_higher_in_find(conn, tmp_path):
    cold_dir = tmp_path / "alpha"
    hot_dir = tmp_path / "zeta"
    cold_dir.mkdir()
    hot_dir.mkdir()
    cold_file = cold_dir / "settings.toml"
    hot_file = hot_dir / "settings.toml"
    cold_file.write_text("# cold\n", encoding="utf-8")
    hot_file.write_text("# hot\n", encoding="utf-8")

    _insert(conn, cold_dir, "settings.toml", "toml", mtime=10)
    hot_did, hot_fid = _insert(conn, hot_dir, "settings.toml", "toml", mtime=10)
    conn.commit()

    peekmod.peek(str(hot_file), conn=conn)

    f_row = conn.execute(
        "SELECT access_count, last_access FROM files WHERE id = ?", (hot_fid,)
    ).fetchone()
    d_row = conn.execute(
        "SELECT access_count, last_access FROM dirs WHERE id = ?", (hot_did,)
    ).fetchone()
    assert f_row["access_count"] == 1 and f_row["last_access"]
    assert d_row["access_count"] == 1 and d_row["last_access"]

    ranked = findmod.find(conn, "settings", limit=5)
    assert len(ranked) == 2
    assert ranked[0]["path"] == str(hot_dir)
