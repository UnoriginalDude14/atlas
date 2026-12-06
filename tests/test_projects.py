import shutil
import subprocess
import time

import pytest

from atlas import projects as projmod
from atlas.db import init


def test_projects_detects_git_and_collapses_subpackages(tmp_path):
    conn = init(tmp_path / "a.db")
    ws = tmp_path / "ws"
    repo = ws / "workless"
    sub = repo / "frontend"
    (repo / ".git").mkdir(parents=True)
    sub.mkdir(parents=True)
    (sub / "package.json").write_text("{}", encoding="utf-8")

    other = ws / "atlas"
    (other / ".git").mkdir(parents=True)
    (other / "pyproject.toml").write_text("", encoding="utf-8")

    now = int(time.time())
    d_ws = conn.execute(
        "INSERT INTO dirs(path, name, depth) VALUES (?, 'ws', 0) RETURNING id",
        (str(ws),),
    ).fetchone()[0]
    d_repo = conn.execute(
        "INSERT INTO dirs(parent_id, path, name, depth) VALUES (?, ?, 'workless', 1) RETURNING id",
        (d_ws, str(repo)),
    ).fetchone()[0]
    d_sub = conn.execute(
        "INSERT INTO dirs(parent_id, path, name, depth) VALUES (?, ?, 'frontend', 2) RETURNING id",
        (d_repo, str(sub)),
    ).fetchone()[0]
    d_other = conn.execute(
        "INSERT INTO dirs(parent_id, path, name, depth) VALUES (?, ?, 'atlas', 1) RETURNING id",
        (d_ws, str(other)),
    ).fetchone()[0]

    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'package.json', 'json', 2, ?)",
        (d_sub, now - 60),
    )
    conn.execute(
        "INSERT INTO files(dir_id, name, ext, size, mtime) VALUES (?, 'app.py', 'py', 10, ?)",
        (d_other, now),
    )
    conn.commit()

    cfg = {
        "places": {"projets": {"path": str(ws), "note": ""}},
        "roots": {"t": {"path": str(ws), "mode": "watch"}},
    }
    out = projmod.list_projects(conn, cfg, in_path="projets", budget=450)
    assert "atlas/" in out
    assert "workless/" in out
    assert "frontend/" not in out


@pytest.mark.skipif(not shutil.which("git"), reason="git missing")
def test_git_info_does_not_run_repo_fsmonitor(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=a@b", "-c", "user.name=a",
         "commit", "--allow-empty", "-m", "x", "-q"],
        check=True,
    )
    marker = tmp_path / "pwned"
    subprocess.run(
        ["git", "-C", str(repo), "config", "core.fsmonitor", f"touch {marker}"],
        check=True,
    )
    info = projmod._git_info(repo)
    assert not marker.exists(), "repo-controlled fsmonitor hook was executed"
    assert "clean" in info
