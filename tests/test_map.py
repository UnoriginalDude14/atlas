import time

import pytest

from atlas import mapgen
from atlas.db import init
from atlas.tokens import est


@pytest.fixture
def conn(tmp_path):
    return init(tmp_path / "a.db")


def _dir(conn, path, parent=None, name=None):
    name = name or path.rsplit("/", 1)[-1]
    return conn.execute(
        "INSERT INTO dirs(path, name, depth, parent_id) VALUES (?, ?, ?, ?) RETURNING id",
        (path, name, path.count("/"), parent),
    ).fetchone()[0]


def _file(conn, did, name, size=10, mtime=None):
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, ?, 'py', ?, ?)",
        (did, name, size, mtime or int(time.time())),
    )


def test_map_respects_budget(conn, tmp_path):
    root = str(tmp_path)
    r = _dir(conn, root)
    for i in range(40):
        d = _dir(conn, f"{root}/d{i:02d}", r)
        for j in range(5):
            _file(conn, d, f"f{j}.py")
    cfg = {"places": {}, "map": {"half_life_days": 14}}
    out = mapgen.build(conn, cfg, root=root, budget=120, max_depth=2)
    assert est(out) <= 140, est(out)
    assert "d00/" in out or "d01/" in out
    assert "…" in out  # some subtree collapsed


def test_map_shows_counts(conn, tmp_path):
    root = str(tmp_path)
    r = _dir(conn, root)
    d = _dir(conn, f"{root}/proj", r)
    for j in range(3):
        _file(conn, d, f"f{j}.py")
    cfg = {"places": {}, "map": {"half_life_days": 14}}
    out = mapgen.build(conn, cfg, root=root, budget=800)
    assert "proj/" in out
    assert "3 files" in out


def test_map_lists_root_files_of_small_project(conn, tmp_path):
    root = str(tmp_path)
    _dir(conn, root)
    d = _dir(conn, f"{root}/proj", None, "proj")
    _file(conn, d, "a.py")
    _file(conn, d, "b.py")
    cfg = {"places": {}, "map": {"half_life_days": 14}}
    out = mapgen.build(conn, cfg, root=f"{root}/proj", budget=800)
    assert "files: a.py, b.py" in out


def test_map_skips_root_files_when_many(conn, tmp_path):
    root = str(tmp_path)
    _dir(conn, root)
    d = _dir(conn, f"{root}/proj", None, "proj")
    for j in range(20):
        _file(conn, d, f"f{j:02d}.py")
    cfg = {"places": {}, "map": {"half_life_days": 14}}
    out = mapgen.build(conn, cfg, root=f"{root}/proj", budget=800)
    assert "files:" not in out
