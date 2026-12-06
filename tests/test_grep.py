import shutil

import pytest

from atlas import grep as grepmod
from atlas.db import init


@pytest.fixture
def env(tmp_path):
    db = init(tmp_path / "a.db")
    tree = tmp_path / "proj"
    tree.mkdir()
    (tree / "app.py").write_text("def handle_invoice(x):\n    return x * 2\n", encoding="utf-8")
    (tree / ".env").write_text("INVOICE_SECRET=super_secret_token_999\n", encoding="utf-8")
    link = tree / "notes.txt"
    link.symlink_to(tree / ".env")
    cfg = {
        "roots": {"t": {"path": str(tree), "mode": "watch"}},
        "exclude": {"dirs": [], "globs": []},
        "deny": {"paths": ["*/.env"]},
        "places": {"projets": {"path": str(tree), "note": ""}},
        "map": {"budget": 800},
    }
    return db, cfg, tree


def test_grep_finds_code_and_gates_secrets_and_symlinks(env):
    conn, cfg, tree = env
    out = grepmod.grep(conn, cfg, "invoice", in_path=str(tree), budget=600)
    assert "app.py:1:" in out
    assert "super_secret_token_999" not in out
    assert ".env" not in out
    assert "notes.txt" not in out


def test_grep_resolves_places_and_caps_budget(env):
    conn, cfg, tree = env
    big = tree / "many.py"
    big.write_text("\n".join(f"needle_line_{i} = 'payload_' + 'x' * 60" for i in range(40)),
                   encoding="utf-8")
    out = grepmod.grep(conn, cfg, "needle_line", in_path="projets", budget=80)
    assert "many.py:" in out
    assert "more matches" in out


def test_grep_python_fallback_when_rg_missing(env, monkeypatch):
    conn, cfg, tree = env
    monkeypatch.setattr(grepmod.shutil, "which", lambda _cmd: None)
    out = grepmod.grep(conn, cfg, "handle_invoice", in_path=str(tree))
    assert "app.py:1:" in out
    assert "super_secret_token_999" not in out


def test_grep_fallback_never_opens_content_detected_secret(env, monkeypatch):
    conn, cfg, tree = env
    secret = tree / "setup_script.py"
    secret.write_text("TOKEN = 'abcdefghijklmnopqrstuvwxyz'\nneedle_here\n")
    conn.execute(
        "INSERT OR REPLACE INTO sensitive(path, rule, detected_at, source) VALUES (?, ?, ?, ?)",
        (str(secret), "test-rule", 0, "content"),
    )
    conn.commit()
    monkeypatch.setattr(grepmod.shutil, "which", lambda _cmd: None)
    opened = []
    real_open = grepmod.os.open

    def spy(path, *args, **kwargs):
        opened.append(str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(grepmod.os, "open", spy)
    out = grepmod.grep(conn, cfg, "needle_here", in_path=str(tree))
    assert "setup_script.py" not in out
    assert str(secret) not in opened


@pytest.mark.skipif(not shutil.which("rg"), reason="rg missing")
def test_iter_rg_never_scans_blocked_paths(env):
    conn, cfg, tree = env
    secret = tree / "visible_secret.py"
    secret.write_text("needle_here = 1\n", encoding="utf-8")
    hits = grepmod._iter_rg(tree, "needle_here", None, False, 5, {str(secret)})
    assert all("visible_secret.py" not in path for path, _, _ in hits)
    assert any(path.endswith("app.py") for path, _, _ in hits) is False  # app.py has no needle


