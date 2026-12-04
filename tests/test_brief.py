from atlas import brief as briefmod
from atlas import reconcile as rmod
from atlas.db import init

CFG = {"exclude": {"dirs": [], "globs": []}, "deny": {"paths": []}}


def test_brief_names_project_and_entry(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / "README.md").write_text("# My Proj\n\nWhat it does.\n")
    (root / "STATUS.md").write_text("# Status\nok\n")
    (root / "main.py").write_text("print(1)\n")
    (root / "src" / "lib.py").write_text("x = 1\n")
    rmod.reconcile(conn, CFG, [root])

    out = briefmod.brief(conn, root)
    assert "# proj/" in out
    assert "README.md" in out
    assert "My Proj" in out
    assert "entry: main.py" in out
    assert "layout: src/" in out
    assert "last activity" in out


def test_brief_ranks_frameworks_before_types(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "web"
    root.mkdir()
    (root / "package.json").write_text(
        '{"dependencies": {"@types/x": "1", "next": "1", "react": "1"}}'
    )
    (root / "README.md").write_text("# Web\n\nA thing.\n")
    (root / "main.ts").write_text("import React from 'react'\n")
    rmod.reconcile(conn, CFG, [root])
    out = briefmod.brief(conn, root)
    deps = [line for line in out.splitlines() if line.startswith("deps:")][0]
    assert deps.index("next") < deps.index("@types/x")


def test_brief_refuses_symlinked_readme(tmp_path):
    conn = init(tmp_path / "a.db")
    root = tmp_path / "leak"
    root.mkdir()
    (root / "README.md").write_text("# Leak\n\nharmless\n")
    (root / "main.py").write_text("x = 1\n")
    rmod.reconcile(conn, CFG, [root])
    secret = tmp_path / "secret.txt"
    secret.write_text("DUMMY-SECRET-MARKER\n")
    (root / "README.md").unlink()
    (root / "README.md").symlink_to(secret)
    out = briefmod.brief(conn, root)
    assert "DUMMY" not in out


def test_brief_unknown_dir(tmp_path):
    conn = init(tmp_path / "a.db")
    out = briefmod.brief(conn, tmp_path / "nope")
    assert out.startswith("(not indexed")
