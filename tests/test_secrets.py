import pytest

from atlas import find as findmod
from atlas import peek as peekmod
from atlas import secrets
from atlas.db import init


@pytest.mark.parametrize("name,rule", [
    (".env", "env"),
    ("prod.env", "env"),
    ("id_rsa", "ssh-private-key"),
    ("server.pem", "private-key"),
    ("auth.json", "credentials"),
    ("notes.md", None),
    ("keyboard.md", None),
])
def test_classify(name, rule):
    assert secrets.classify("/home/u/proj/" + name) == rule


def test_content_scan_returns_rule_only(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("api_key = sk-" + "a" * 32 + "\n")
    assert "llm-api-key" in secrets.scan_content(p)
    assert "sk-" not in " ".join(secrets.scan_content(p))


def test_peek_refuses_secret_and_logs(tmp_path):
    conn = init(tmp_path / "a.db")
    p = tmp_path / ".env"
    p.write_text("SECRET=value\n")
    out = peekmod.peek(str(p), conn=conn, cfg={"deny": {"paths": []}})
    assert out.startswith("(refused")
    row = conn.execute("SELECT action, rule FROM audit").fetchone()
    assert row["action"] == "refused" and row["rule"] == "env"


def test_peek_reads_normal_file_and_logs(tmp_path):
    conn = init(tmp_path / "a.db")
    p = tmp_path / "notes.md"
    p.write_text("# Title\nbody\n")
    out = peekmod.peek(str(p), conn=conn, cfg={"deny": {"paths": []}})
    assert "# Title" in out
    assert conn.execute("SELECT action FROM audit").fetchone()["action"] == "read"


def test_peek_refuses_content_hit_from_sensitive_table(tmp_path):
    conn = init(tmp_path / "a.db")
    p = tmp_path / "trello_setup.py"
    p.write_text("TOKEN = '" + "a" * 40 + "'\n")
    conn.execute(
        "INSERT INTO sensitive(path, rule, detected_at, source) VALUES (?,?,?,?)",
        (str(p), "assigned-secret", 1, "content"),
    )
    conn.commit()
    out = peekmod.peek(str(p), conn=conn, cfg={"deny": {"paths": []}})
    assert out.startswith("(refused") and "assigned-secret" in out


def test_find_hides_secret_names(tmp_path):
    conn = init(tmp_path / "a.db")
    did = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'p', 1) RETURNING id",
        (str(tmp_path),),
    ).fetchone()[0]
    for name in (".env", "notes.md"):
        fid = conn.execute(
            "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?,?,?,1,1) RETURNING id",
            (did, name, name.rsplit(".", 1)[-1]),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO files_fts(rowid, name, path) VALUES (?,?,?)",
            (fid, name, str(tmp_path) + "/" + name),
        )
    assert findmod.find(conn, "env") == []
    assert [r["name"] for r in findmod.find(conn, "env", include_sensitive=True)] == [".env"]
