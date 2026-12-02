import threading

from atlas import watcher
from atlas.db import init


class Event:
    def __init__(self, path, event_type="modified"):
        self.src_path = str(path)
        self.event_type = event_type
        self.is_directory = False
        self.dest_path = None


def test_handler_drops_db_and_excluded(tmp_path):
    cfg = {"exclude": {"dirs": ["node_modules"], "globs": []},
           "deny": {"paths": [str(tmp_path / "deny")]}}
    pending = {}
    lock = threading.Lock()
    db_dir = tmp_path / "data"
    h = watcher._make_handler(cfg, pending, lock, str(db_dir))

    h.on_any_event(Event(db_dir / "atlas.db-wal"))
    h.on_any_event(Event(tmp_path / "node_modules" / "x.js"))
    h.on_any_event(Event(tmp_path / "deny" / "secret.txt"))
    assert pending == {}

    h.on_any_event(Event(tmp_path / "notes.md"))
    assert list(pending) == [str(tmp_path / "notes.md")]


def test_really_changed_filters_metadata(tmp_path):
    conn = init(tmp_path / "a.db")
    f = tmp_path / "a.txt"
    f.write_text("x")
    cache = {}
    watcher._upsert(conn, f, cache)
    conn.commit()
    assert watcher._really_changed(conn, f) is False
    f.write_text("longer content")
    assert watcher._really_changed(conn, f) is True


def test_replay_applies_without_events(tmp_path):
    conn = init(tmp_path / "a.db")
    f = tmp_path / "a.txt"
    f.write_text("x")
    cache = {}
    watcher.replay(conn, {str(f): ("created", None)}, cache)
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    assert conn.execute(
        "SELECT file_count FROM dirs WHERE path = ?", (str(tmp_path),)
    ).fetchone()[0] == 1

    watcher.replay(conn, {str(f): ("deleted", None)}, cache)
    assert conn.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 0
