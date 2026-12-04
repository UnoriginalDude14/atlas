import json
import time

from atlas import health as h


def _write(tmp_path, **kw):
    payload = {"ts": int(time.time()), "seconds": 9.0, "cpu_seconds": 8.0,
               "maxrss_mb": 100.0, "walked": 10, "changed": 0}
    payload.update(kw)
    (tmp_path / "a.db.health.json").write_text(json.dumps(payload))


def test_health_ok(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas.config.data_path", lambda: tmp_path / "a.db")
    _write(tmp_path)
    ok, msg = h.health()
    assert ok and msg.startswith("OK")


def test_health_alerts_on_cpu_rss_and_staleness(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas.config.data_path", lambda: tmp_path / "a.db")
    _write(tmp_path, seconds=200.0, cpu_seconds=65.0, maxrss_mb=900.0,
           ts=int(time.time()) - 6 * 3600)
    ok, msg = h.health()
    assert not ok and msg.startswith("ALERTE")
    for needle in ("cpu", "rss", "stale"):
        assert needle in msg


def test_health_missing_record_is_not_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas.config.data_path", lambda: tmp_path / "a.db")
    ok, msg = h.health()
    assert ok and "no burst" in msg
