import json
import time

from atlas import fresh


def test_freshness_unknown_without_record(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas.config.data_path", lambda: tmp_path / "a.db")
    assert fresh.age_seconds() is None
    assert "unknown" in fresh.line()
    assert fresh.stale() is True


def test_freshness_ages(tmp_path, monkeypatch):
    monkeypatch.setattr("atlas.config.data_path", lambda: tmp_path / "a.db")
    p = tmp_path / "a.db.health.json"
    p.write_text(json.dumps({"ts": int(time.time()) - 300}))
    assert not fresh.stale()
    assert fresh.line().startswith("index: 5 min")
    p.write_text(json.dumps({"ts": int(time.time()) - 3 * 3600}))
    assert fresh.stale()
    assert fresh.line().startswith("⚠ index is 3.0 h old")
