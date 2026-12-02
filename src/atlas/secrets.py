"""Secret detection: filenames first, contents only on explicit deep scan.

Atlas never stores a secret value. Name rules run on metadata already in the
index; content rules run only when the user asks for `atlas scan --deep`, and
only the rule name is kept.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

NAME_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("ssh-private-key", ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")),
    ("private-key", ("*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.ppk")),
    ("env", (".env", "*.env", ".env.*")),
    ("credentials", ("credentials", "credentials.json", "auth.json",
                     "*.kdbx", "*.kdb", "wallet.dat", "*.ovpn")),
    ("netrc", (".netrc", "_netrc")),
    ("package-auth", (".npmrc", ".pypirc", ".cargo/credentials",
                      ".gem/credentials", ".composer/auth.json")),
    ("git-credential", (".git-credentials",)),
    ("browser-secret", ("cookies", "login data", "logins.json", "key4.db", "cert9.db")),
]

PATH_RULES: list[tuple[str, str]] = [
    (".aws/credentials", "aws-credentials"),
    (".docker/config.json", "docker-auth"),
    (".config/gcloud/application_default_credentials.json", "gcloud-credentials"),
    ("/etc/shadow", "shadow"),
]

CONTENT_RULES: list[tuple[str, re.Pattern]] = [
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("llm-api-key", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{20,}\b")),
    ("slack-token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b")),
    ("assigned-secret", re.compile(
        r"""(?i)\b(?:api[_-]?key|secret|token|password|passwd)\b\s*[:=]\s*['"][A-Za-z0-9/_\-\.\+]{20,}['"]""")),
]

TEXT_EXTS = {".txt", ".md", ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg",
             ".conf", ".sh", ".zsh", ".bash", ".py", ".js", ".ts", ".env",
             ".xml", ".properties", ".sql", ".rs", ".go", ".java"}


def classify(path: Path | str) -> str | None:
    """Rule name for a path, from its name/path only. Never reads the file."""
    s = str(path).replace("\\", "/").lower()
    for frag, rule in PATH_RULES:
        if low_match(s, frag):
            return rule
    name = s.rsplit("/", 1)[-1]
    for rule, patterns in NAME_RULES:
        for pat in patterns:
            if fnmatch.fnmatch(name, pat):
                return rule
    return None


def low_match(s: str, frag: str) -> bool:
    return s.endswith(frag) or s == frag or (frag.startswith("/") and frag in s)


def scan_content(path: Path | str, max_bytes: int = 1_000_000) -> list[str]:
    """Rule names matched in a file's text. The match itself is discarded."""
    p = Path(path)
    try:
        if p.stat().st_size > max_bytes:
            return []
        data = p.read_bytes()[:max_bytes]
    except OSError:
        return []
    if b"\x00" in data[:4096]:
        return []
    text = data.decode("utf-8", "replace")
    return [rule for rule, rx in CONTENT_RULES if rx.search(text)]
