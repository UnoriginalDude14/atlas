"""Path helpers that do not assume a POSIX separator.

SQLite stores whatever the OS gives us (`/` on Linux, `\\` on Windows), so any
`LIKE` prefix must use `os.sep` rather than a hardcoded slash.
"""

from __future__ import annotations

import os


def under(p: str) -> str:
    """Prefix for `startswith`: the directory plus one separator."""
    return str(p).rstrip("/\\") + os.sep


def like_escape(s: str) -> str:
    """Escape LIKE metacharacters so a path containing % or _ stays literal."""
    return str(s).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def like_prefix(p: str) -> str:
    """Pattern for `LIKE ... ESCAPE '\\'`: everything below the directory."""
    return like_escape(under(p)) + "%"
