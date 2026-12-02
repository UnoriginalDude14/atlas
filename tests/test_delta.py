import sqlite3

import pytest

from atlas import config as cfgmod
from atlas.db import init
from atlas.delta import get_delta, get_cursor, set_cursor


@pytest.fixture
def conn(tmp_path):
    c = init(tmp_path / "a.db")
    yield c
    c.close()


def _event(conn, path, op="write", source="fs", ts=1000):
    conn.execute(
        "INSERT INTO events(ts, source, op, path) VALUES (?, ?, ?, ?)",
        (ts, source, op, path),
    )


def test_first_delta_initialises_cursor(conn):
    _event(conn, "/home/u/a.txt")
    assert get_delta(conn, "t") == ""
    assert get_cursor(conn, "t") == 1


def test_delta_reports_and_advances(conn):
    _event(conn, "/home/u/a.txt")
    get_delta(conn, "t")  # cursor at 1
    _event(conn, "/home/u/proj/x.py")
    _event(conn, "/home/u/proj/y.py")
    out = get_delta(conn, "t")
    assert "2 files changed" in out
    assert "proj" in out
    assert get_cursor(conn, "t") == 3
    assert get_delta(conn, "t") == ""


def test_delta_app_event(conn):
    set_cursor(conn, "t", 0)
    _event(conn, "obsidian", op="install", source="app")
    out = get_delta(conn, "t")
    assert "installed: obsidian" in out
