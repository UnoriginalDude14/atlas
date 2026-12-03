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


def test_brief_unknown_dir(tmp_path):
    conn = init(tmp_path / "a.db")
    out = briefmod.brief(conn, tmp_path / "nope")
    assert out.startswith("(not indexed")
