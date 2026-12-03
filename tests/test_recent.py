import time

from atlas import recent as rmod
from atlas.db import init


def _setup(conn, tmp_path):
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'dl', 1) RETURNING id",
        (str(tmp_path),),
    ).fetchone()[0]
    now = int(time.time())
    for name, size, mt in (
        ("old.pdf", 10, now - 86400 * 3),
        ("new.pdf", 2048, now - 300),
        ("mid.pdf", 1024, now - 7200),
    ):
        conn.execute(
            "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, ?, 'pdf', ?, ?)",
            (did, name, size, mt),
        )
    conn.commit()
    return did


def test_recent_orders_by_mtime(tmp_path):
    conn = init(tmp_path / "a.db")
    _setup(conn, tmp_path)
    rows = rmod.recent(conn, str(tmp_path), since_minutes=1440, limit=10)
    assert [r["name"] for r in rows] == ["new.pdf", "mid.pdf"]
    assert rows[0]["size"] == 2048


def test_recent_scoped_to_other_dir(tmp_path):
    conn = init(tmp_path / "a.db")
    _setup(conn, tmp_path)
    assert rmod.recent(conn, str(tmp_path / "elsewhere")) == []


def test_human_size_and_age():
    assert rmod.human_size(2048) == "2.0 KB"
    assert rmod.human_size(5) == "5 B"
    assert rmod.age(int(time.time()) - 30).endswith("s ago")
