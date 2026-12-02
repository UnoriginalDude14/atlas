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


def one_line(path: Path | str, max_chars: int = MAX_CHARS) -> str | None:
    p = Path(path)
    if secrets.classify(p):
        return None
    ext = p.suffix.lower().lstrip(".")
    try:
        st = p.stat()
    except OSError:
        return None
    if ext in TEXT_EXT:
        try:
            head = p.read_bytes()[:4096].decode("utf-8", "replace")
        except OSError:
            return None
        line = from_text(head, max_chars)
        return line or f"text · {_size(st.st_size)}"
    return f"{KIND.get(ext, ext.upper() or 'file')} · {_size(st.st_size)}"


def digest(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]
