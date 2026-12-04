"""One-line derived summaries, stored in the index — never written to files.

Text files: first heading or non-empty line. Binaries: type and size, without
reading the content. Secret-like paths never get a summary.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import secrets

MAX_CHARS = 90
TEXT_EXT = {e.lstrip(".").lower() for e in secrets.TEXT_EXTS} | {"", "md", "rst", "log", "csv"}

KIND = {
    "pdf": "PDF", "png": "PNG", "jpg": "JPEG", "jpeg": "JPEG", "webp": "WebP",
    "gif": "GIF", "svg": "SVG", "mp4": "MP4", "mkv": "MKV", "webm": "WebM",
    "mp3": "MP3", "wav": "WAV", "flac": "FLAC", "ogg": "OGG", "zip": "ZIP",
    "tar": "TAR", "gz": "GZ", "xz": "XZ", "7z": "7Z", "pt": "PyTorch",
    "onnx": "ONNX", "safetensors": "Safetensors", "db": "SQLite",
    "sqlite": "SQLite", "sqlite3": "SQLite", "iso": "ISO", "exe": "EXE",
    "service": "systemd unit", "timer": "systemd timer", "desktop": "desktop entry",
}


def _size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 ** 2:
        return f"{n / 1024:.0f} KB"
    if n < 1024 ** 3:
        return f"{n / 1024 ** 2:.1f} MB"
    return f"{n / 1024 ** 3:.1f} GB"


def from_text(text: str, max_chars: int = MAX_CHARS) -> str | None:
    for line in text.splitlines()[:40]:
        s = line.strip()
        if not s or s.startswith("```"):
            continue
        s = s.lstrip('#>*- \t"').strip()
        if s:
            return s[:max_chars]
    return None


def dirs_summary(conn, cfg: dict, prefix: str | None = None,
                 limit: int = 500) -> int:
    """One line per directory, taken from its README/INDEX/largest .md."""
    from . import config as cfgmod
    from . import peek as peekmod
    from .paths import like_prefix

    where = "d.summary IS NULL"
    params: list = []
    if prefix:
        where += " AND (d.path = ? OR d.path LIKE ? ESCAPE '\\')"
        params += [prefix, like_prefix(prefix)]
    rows = conn.execute(
        f"""SELECT d.id AS did, d.path, f.name, f.size
            FROM dirs d JOIN files f ON f.dir_id = d.id
            WHERE {where} AND (lower(f.name) LIKE 'readme%'
                               OR lower(f.name) LIKE 'index%'
                               OR lower(f.name) LIKE '%.md')
            ORDER BY d.id,
              CASE WHEN lower(f.name) LIKE 'readme%' THEN 0
                   WHEN lower(f.name) LIKE 'index%' THEN 1 ELSE 2 END,
              f.size DESC""",
        params,
    ).fetchall()
    seen: set[int] = set()
    sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
    done = 0
    for r in rows:
        if r["did"] in seen:
            continue
        seen.add(r["did"])
        text = peekmod.read_safe(Path(r["path"]) / r["name"], cfg, limit=8192,
                                 sensitive=sens)
        if text is None:
            continue
        line = from_text(text)
        if line:
            conn.execute("UPDATE dirs SET summary = ? WHERE id = ?",
                         (line[:120], r["did"]))
            done += 1
        if done >= limit:
            break
    conn.commit()
    return done


def one_line(path: Path | str, max_chars: int = MAX_CHARS,
             sensitive: set[str] | None = None) -> str | None:
    p = Path(path)
    if secrets.classify(p):
        return None
    if sensitive is not None and str(p) in sensitive:
        return None
    ext = p.suffix.lower().lstrip(".")
    try:
        st = p.stat()
    except OSError:
        return None
    if ext in TEXT_EXT:
        from . import peek as peekmod
        text = peekmod.read_safe(p, None, limit=4096)
        if text is None:
            return None
        return from_text(text) or f"text · {_size(st.st_size)}"
    return f"{KIND.get(ext, ext.upper() or 'file')} · {_size(st.st_size)}"


def digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
