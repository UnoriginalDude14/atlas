from atlas import peek as peekmod
from atlas.db import init


def test_peek_python_structural_outline(tmp_path):
    p = tmp_path / "engine.py"
    p.write_text(
        '"""Workflow engine core."""\n'
        "import os\n\n"
        "class Runner:\n"
        "    def start(self, job):\n"
        "        return job\n\n"
        "def run_once(conn, cfg):\n"
        "    return True\n",
        encoding="utf-8",
    )
    out = peekmod.peek(str(p))
    assert "L4 class Runner" in out
    assert "L5   def start()" in out
    assert "L8 def run_once(conn, cfg)" in out


def test_peek_typescript_structural_outline(tmp_path):
    p = tmp_path / "page.tsx"
    p.write_text(
        '"use client";\n'
        "export interface RunRow { id: number }\n"
        "export function DashboardPage() {\n"
        "  return null;\n"
        "}\n",
        encoding="utf-8",
    )
    out = peekmod.peek(str(p))
    assert "L2 export interface RunRow" in out
    assert "L3 export function DashboardPage" in out


def test_peek_markdown_keeps_headings(tmp_path):
    p = tmp_path / "README.md"
    p.write_text("# Atlas\n\nIntro line\n\n## Install\n", encoding="utf-8")
    out = peekmod.peek(str(p))
    assert "# Atlas" in out
    assert "## Install" in out
