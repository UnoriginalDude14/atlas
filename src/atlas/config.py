"""Manifest loading, default paths, OS-specific defaults, exclusion matching."""

from __future__ import annotations

import fnmatch
import os
import sys
import tomllib
from pathlib import Path

DEFAULT_EXCLUDE_DIRS = [
    "node_modules", ".git", ".cache", "cache", ".venv", "venv", "__pycache__",
    ".npm", ".cargo", ".rustup", ".gradle", ".m2", "target", "dist",
    "build", "bin", "obj", ".vs", ".idea", ".next", "AppData",
    "Library/Caches", ".Trash", "Trash", ".snapshots", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "ckpt", "checkpoints", ".ipynb_checkpoints",
    # caches, browser/Electron stores, game runtimes
    "Cache", "Cache_Data", "CachedData", "Code Cache", "GPUCache",
    "ShaderCache", "DawnCache", "htmlcache", "blob_storage",
    "Service Worker", "Partitions", "appstream", "steamapps",
    "steamrt64", "compatdata", "shadercache", ".curator_backups",
    "node-compile-cache",
]
DEFAULT_EXCLUDE_GLOBS = [
    "*.tmp", "*.swp", "*.pyc", "~$*", "Thumbs.db", ".DS_Store",
    "*/.local/share/Steam*", "*/.local/share/flatpak*",
    "*/.local/share/umu*", "*/.local/share/uv*",
    "*/.config/mozilla*", "*/.hermes/cache*", "*/.hermes/installs*",
    "*/.hermes/tools*", "*/.hermes/.curator_backups*",
    "*/.hermes/hermes-agent*", "*/.hermes/plugin-catalog*",
    "*/.hermes/logs*", "*/.hermes/whatsapp*", "*/.hermes/browser-profile*",
    "*/.hermes/state.db*", "*/.hermes/sessions*", "*/.hermes/runtime*",
    "*/.hermes/gateway*", "*/.local/share/atlas*", "*/.hermes",
    "*/.local/state*", "*/.hermes-tmp.*", "*/.goutputstream-*",
    "*/.wine/drive_c/windows*",
    "*/.config/chromium*", "*/WidevineCdm*", "*/component_crx_cache*",
]
DEFAULT_DENY = [
    "~/.ssh", "~/.gnupg", "~/.secrets", "~/.password-store",
    "~/.config/BraveSoftware", "~/.config/google-chrome", "~/.mozilla",
    "~/.config/mozilla", "~/.hermes/browser-profile", "~/.hermes/whatsapp",
    "~/.hermes/.env", "~/.hermes/auth.json", "~/.hermes/state-snapshots",
    "~/.codex/auth.json", "~/.steam",
    "~/.config/heroic/gog_store/auth.json", "~/.var/app/*/config/*auth*",
    "*/.env", "*/.env.*",
]

KNOWN_PLACES = [
    ("downloads", "Downloads", "recent drops"),
    ("documents", "Documents", "long-term"),
    ("desktop", "Desktop", ""),
    ("pictures", "Pictures", ""),
    ("music", "Music", ""),
    ("videos", "Videos", ""),
]


def config_path() -> Path:
    if os.environ.get("ATLAS_CONFIG"):
        return Path(os.environ["ATLAS_CONFIG"]).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
        return base / "Atlas" / "atlas.toml"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Atlas" / "atlas.toml"
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "atlas" / "atlas.toml"


def data_path() -> Path:
    if os.environ.get("ATLAS_DB"):
        return Path(os.environ["ATLAS_DB"]).expanduser()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local")))
        return base / "Atlas" / "atlas.db"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Atlas" / "atlas.db"
    return Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share"))) / "atlas" / "atlas.db"


def expand(p: str) -> Path:
    return Path(os.path.expanduser(str(p)))


def detect_places() -> dict:
    places = {}
    xdg = {}
    try:
        p = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "user-dirs.dirs"
        if p.exists():
            for line in p.read_text(errors="replace").splitlines():
                line = line.strip()
                if line.startswith("XDG_") and "=" in line:
                    k, v = line.split("=", 1)
                    xdg[k.strip()] = v.strip().strip('"').replace("$HOME", str(Path.home()))
    except OSError:
        pass
    mapping = {
        "downloads": ("XDG_DOWNLOAD_DIR", "Downloads", "recent drops"),
        "documents": ("XDG_DOCUMENTS_DIR", "Documents", "long-term"),
        "desktop": ("XDG_DESKTOP_DIR", "Desktop", ""),
        "pictures": ("XDG_PICTURES_DIR", "Pictures", ""),
        "music": ("XDG_MUSIC_DIR", "Music", ""),
        "videos": ("XDG_VIDEOS_DIR", "Videos", ""),
    }
    for name, (key, fallback, note) in mapping.items():
        candidate = xdg.get(key) or str(Path.home() / fallback)
        if Path(candidate).is_dir():
            places[name] = {"path": candidate, "note": note}
    projet = Path.home() / "Ai" / "projet"
    if projet.is_dir():
        places["projets"] = {"path": str(projet), "note": "active code"}
    return places


def default_config() -> dict:
    return {
        "version": 1,
        "roots": {"home": {"path": "~", "mode": "watch"}},
        "exclude": {"dirs": list(DEFAULT_EXCLUDE_DIRS), "globs": list(DEFAULT_EXCLUDE_GLOBS)},
        "deny": {"paths": list(DEFAULT_DENY)},
        "places": detect_places(),
        "map": {"budget": 800, "cold_days": 180, "half_life_days": 14},
        "summaries": {"mode": "extractive"},
    }


def load(path: str | None = None) -> dict:
    p = expand(path) if path else config_path()
    cfg = tomllib.loads(p.read_text()) if p.exists() else {}
    d = default_config()
    cfg.setdefault("version", d["version"])
    cfg.setdefault("roots", d["roots"])
    exc = cfg.setdefault("exclude", {})
    exc.setdefault("dirs", d["exclude"]["dirs"])
    exc.setdefault("globs", d["exclude"]["globs"])
    cfg.setdefault("deny", d["deny"])
    cfg.setdefault("places", d["places"])
    cfg.setdefault("map", d["map"])
    cfg.setdefault("summaries", d["summaries"])
    return cfg


def write_default(path: str | None = None) -> Path:
    p = expand(path) if path else config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# atlas.toml — generated by `atlas init`",
        "version = 1",
        "",
        "[roots]",
        'home = { path = "~", mode = "watch" }',
        "",
        "[exclude]",
        "dirs = [",
    ]
    lines += [f'  "{d}",' for d in DEFAULT_EXCLUDE_DIRS]
    lines += ["]", "globs = ["]
    lines += [f'  "{g}",' for g in DEFAULT_EXCLUDE_GLOBS]
    lines += ["]", "", "[deny]", "paths = ["]
    lines += [f'  "{p_}",' for p_ in DEFAULT_DENY]
    lines += ["]", "", "[places]"]
    for name, spec in detect_places().items():
        lines.append(f'{name} = {{ path = "{spec["path"]}", note = "{spec["note"]}" }}')
    lines += ["", "[map]", "budget = 800", "cold_days = 180", "half_life_days = 14",
              "", "[summaries]", 'mode = "extractive"', ""]
    p.write_text("\n".join(lines))
    return p


def _norm(s: str) -> str:
    return s.lower() if sys.platform == "win32" else s


def is_denied(cfg: dict, path: Path | str) -> bool:
    p = _norm(str(path))
    for raw in cfg.get("deny", {}).get("paths", []):
        d = _norm(str(expand(raw)))
        if p == d or p.startswith(d + os.sep) or fnmatch.fnmatch(p, d):
            return True
    return False


def filters(cfg: dict):
    """Cheap leaf-only exclusion checks, safe for os.walk.

    Parents are pruned before descending, so a file's ancestors were already
    accepted; checking the whole chain again per file multiplies the cost by the
    depth (~8x on a real tree)."""
    dirs = {_norm(d) for d in cfg.get("exclude", {}).get("dirs", [])}
    globs = [_norm(g) for g in cfg.get("exclude", {}).get("globs", [])]
    name_globs = [g for g in globs if "/" not in g]
    path_globs = [g for g in globs if "/" in g]
    deny = [_norm(str(expand(str(p)))) for p in cfg.get("deny", {}).get("paths", [])]

    def excluded(path: Path | str) -> bool:
        p = Path(path)
        n = _norm(p.name)
        if n in dirs:
            return True
        if any(fnmatch.fnmatch(n, g) for g in name_globs):
            return True
        full = _norm(str(p))
        return any(fnmatch.fnmatch(full, g) for g in path_globs)

    def denied(path: Path | str) -> bool:
        full = _norm(str(path))
        return any(full == d or full.startswith(d + os.sep) or fnmatch.fnmatch(full, d)
                   for d in deny)

    return excluded, denied


def is_excluded(cfg: dict, path: Path | str) -> bool:
    p = Path(path)
    dirs = {_norm(d) for d in cfg.get("exclude", {}).get("dirs", [])}
    globs = [_norm(g) for g in cfg.get("exclude", {}).get("globs", [])]
    # Check the path and every ancestor: a file inside node_modules/cache is
    # excluded even though its own name is innocent.
    for q in (p, *p.parents):
        name = _norm(q.name)
        if name in dirs:
            return True
        full = _norm(str(q))
        for g in globs:
            if fnmatch.fnmatch(full, g) or fnmatch.fnmatch(name, g):
                return True
    return False


def roots(cfg: dict) -> list[Path]:
    out = []
    for spec in cfg.get("roots", {}).values():
        if spec.get("mode", "watch") in ("watch", "map-only"):
            p = expand(spec["path"])
            if p.is_dir():
                out.append(p)
    return out
