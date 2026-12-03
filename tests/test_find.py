import pytest

from atlas import find as findmod
from atlas.db import init


@pytest.fixture
def conn(tmp_path):
    return init(tmp_path / "a.db")


def test_find_returns_indexed_name(conn, tmp_path):
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'docs', 1) RETURNING id",
        (str(tmp_path),),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'facture_mars.pdf', 'pdf', 5, 1)",
        (did,),
    )
    fid = conn.execute("SELECT id FROM files").fetchone()[0]
    conn.execute(
        "INSERT INTO files_fts(rowid, name, path) VALUES (?, 'facture_mars.pdf', ?)",
        (fid, str(tmp_path) + "/facture_mars.pdf"),
    )
    out = findmod.find(conn, "facture", limit=5)
    assert out and out[0]["name"] == "facture_mars.pdf"


def test_find_empty(conn):
    assert findmod.find(conn, "nothing-here") == []


def test_format_explains_by_default():
    results = [{"path": "/home/x", "name": "a.md", "confidence": 0.9,
                "summary": "Budget 2027"}]
    assert "— Budget 2027" in findmod.format_results(results)
    assert "Budget" not in findmod.format_results(results, explain=False)
