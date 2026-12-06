"""Atlas CLI."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def _load(args):
    from . import config as cfgmod
    from . import db as dbmod
    cfg = cfgmod.load(getattr(args, "config", None))
    conn = dbmod.ensure(cfgmod.data_path())
    return cfg, conn


def _foot(text: str, quiet: bool = False) -> None:
    if not quiet and text:
        from .tokens import est
        print(f"(tokens: {est(text)})")

def _config_arg(p: argparse.ArgumentParser) -> None:
    p.add_argument("-c", "--config", default=None, help="path to atlas.toml")

def cmd_init(args) -> int:
    from . import config as cfgmod
    from . import db as dbmod
    manifest = Path(args.config).expanduser() if args.config else cfgmod.config_path()
    exists = manifest.exists()
    if not exists or args.force:
        p = cfgmod.write_default(args.config)
        print(f"manifest: {p}")
    else:
        print(f"manifest: {manifest} (exists, use --force)")
    dbmod.ensure(cfgmod.data_path())
    conn = dbmod.ensure(cfgmod.data_path())
    cur = conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]
    conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES ('cursor:default', ?)", (str(cur),))
    conn.commit()
    print(f"index:    {cfgmod.data_path()}")
    print("next:     atlas index")
    return 0

def cmd_index(args) -> int:
    from . import config as cfgmod
    from . import indexer
    cfg, conn = _load(args)
    roots = [Path(r).expanduser() for r in args.root] if args.root else None
    stats = indexer.index(conn, cfg, roots, quiet=args.quiet, rebuild=args.rebuild,
                          db_path=cfgmod.data_path())
    print(f"indexed {stats['files']:,} files · {stats['dirs']:,} dirs")
    return 0

def cmd_find(args) -> int:
    from . import find as findmod
    from . import fresh
    cfg, conn = _load(args)
    results = findmod.find(conn, args.query, args.limit, args.in_path, args.ext,
                           include_sensitive=args.include_sensitive)
    text = findmod.format_results(results, explain=args.explain)
    if text and fresh.stale():
        text = fresh.line() + "\n" + text
    if text:
        print(text)
        _foot(text, args.quiet)
    else:
        print("(no match)")
    return 0

def cmd_map(args) -> int:
    from . import mapgen
    cfg, conn = _load(args)
    budget = args.budget or cfg.get("map", {}).get("budget", 800)
    text = mapgen.build(conn, cfg, args.path, budget, args.depth, args.bytes)
    print(text)
    _foot(text, args.quiet)
    return 0

def cmd_delta(args) -> int:
    from . import delta as deltamod
    cfg, conn = _load(args)
    text = deltamod.get_delta(conn, args.cursor, args.cap)
    if text:
        print(text)
        _foot(text, args.quiet)
    elif not args.quiet:
        print("(no changes)")
    return 0

def cmd_peek(args) -> int:
    from . import peek as peekmod
    cfg, conn = _load(args)
    text = peekmod.peek(args.path, args.lines, conn=conn, cfg=cfg)
    print(text)
    _foot(text, args.quiet)
    return 0

def cmd_scan(args) -> int:
    from . import scan as scanmod
    cfg, conn = _load(args)
    print(scanmod.scan(conn, cfg, deep=args.deep, limit=args.limit))
    return 0

def cmd_audit(args) -> int:
    from . import audit as auditmod
    cfg, conn = _load(args)
    print(auditmod.tail(conn, args.limit))
    return 0

def cmd_recent(args) -> int:
    from . import recent as recentmod
    from . import reconcile as reconmod
    cfg, conn = _load(args)
    root = None
    if args.in_path:
        place = cfg.get("places", {}).get(args.in_path)
        root = str(Path(place["path"]).expanduser()) if place else str(Path(args.in_path).expanduser())
        if args.fresh and Path(root).is_dir() and Path(root).resolve() != Path.home().resolve():
            reconmod.reconcile(conn, cfg, [Path(root)])
    rows = recentmod.recent(conn, root, args.since, args.limit)
    if not rows:
        print("(nothing recent)")
        return 0
    home = str(Path.home())
    for r in rows:
        p = f"{r['path']}/{r['name']}"
        if p.startswith(home):
            p = "~" + p[len(home):]
        line = f"{p}  {recentmod.human_size(r['size'])}  {recentmod.age(r['mtime'])}"
        if r.get("summary") and not args.quiet:
            line += f"  — {r['summary']}"
        print(line)
    return 0

def cmd_dirs(args) -> int:
    from . import dirs as dirsmod
    cfg, conn = _load(args)
    target = Path(args.path).expanduser() if args.path else Path.cwd()
    if args.empty:
        mode = "empty"
    elif args.junk:
        mode = "junk"
    elif args.stale is not None:
        mode = "stale"
    else:
        mode = "list"
    print(dirsmod.render(conn, target, mode, args.stale or 365, args.limit))
    return 0

def cmd_dupes(args) -> int:
    from . import dupes as dupesmod
    cfg, conn = _load(args)
    res = dupesmod.find_dupes(conn, cfg, args.min_size, args.max_size, args.limit)
    print(dupesmod.format_dupes(res, args.limit))
    return 0

def cmd_health(args) -> int:
    import subprocess
    from . import health as healthmod
    ok, msg = healthmod.health(args.max_seconds, args.max_rss)
    if not ok or not args.quiet:
        print(msg)
    if not ok and args.notify:
        try:
            subprocess.run(["notify-send", "Atlas", msg], timeout=3,
                           capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass
    return 0 if ok else 1

def cmd_brief(args) -> int:
    from . import brief as briefmod
    from .tokens import est
    cfg, conn = _load(args)
    target = Path(args.path).expanduser() if args.path else Path.cwd()
    text = briefmod.brief(conn, target, args.budget, cfg)
    print(text)
    print(f"(tokens: {est(text)})")
    return 0

def cmd_grep(args) -> int:
    from . import grep as grepmod
    cfg, conn = _load(args)
    text = grepmod.grep(
        conn, cfg, args.pattern,
        in_path=args.in_path, ext=args.ext, budget=args.budget,
        max_matches=args.limit, case_sensitive=args.case_sensitive,
        tool="grep",
    )
    print(text)
    _foot(text, args.quiet)
    return 0

def cmd_projects(args) -> int:
    from . import projects as projectsmod
    cfg, conn = _load(args)
    text = projectsmod.list_projects(
        conn, cfg, in_path=args.in_path, budget=args.budget, limit=args.limit,
    )
    print(text)
    _foot(text, args.quiet)
    return 0

def cmd_reconcile(args) -> int:
    from . import reconcile as reconmod
    cfg, conn = _load(args)
    roots = [Path(args.root)] if args.root else None
    r = reconmod.reconcile(conn, cfg, roots)
    if not args.quiet:
        print(f"reconciled: +{r['added']} ~{r['changed']} -{r['deleted']} "
              f"({r['walked']:,} files, {r['seconds']}s)")
    return 0

def cmd_summarize(args) -> int:
    from . import audit as auditmod
    from . import config as cfgmod
    from . import peek as peekmod
    from . import summarize as summod
    from .paths import like_prefix
    cfg, conn = _load(args)
    if getattr(args, "dirs", False):
        prefix = str(Path(args.in_path).expanduser()) if args.in_path else None
        n = summod.dirs_summary(conn, cfg, prefix, args.limit)
        print(f"{n} directory summaries written")
        return 0
    prefix = str(Path(args.in_path).expanduser()) if args.in_path else None
    where = "f.size <= ?"
    params: list = [args.max_bytes]
    if prefix:
        where += " AND (d.path = ? OR d.path LIKE ? ESCAPE '\\')"
        params += [prefix, like_prefix(prefix)]
    rows = conn.execute(
        f"""SELECT f.id, f.name, f.size, d.path FROM files f JOIN dirs d ON d.id = f.dir_id
            WHERE {where} ORDER BY f.mtime DESC LIMIT ?""",
        (*params, args.limit),
    ).fetchall()
    n = 0
    sens = {r[0] for r in conn.execute("SELECT path FROM sensitive")}
    for r in rows:
        p = Path(r["path"]) / r["name"]
        if cfgmod.is_denied(cfg, p) or str(p) in sens:
            continue
        s = summod.one_line(p, sensitive=sens)
        if s:
            head = peekmod.read_safe(p, cfg, limit=4096, sensitive=sens) or s
            conn.execute("UPDATE files SET summary = ?, summary_hash = ? WHERE id = ?",
                         (s, summod.digest(head), r["id"]))
            n += 1
    conn.commit()
    auditmod.log(conn, "summarize", "scan", "index", detail=f"{n} files")
    print(f"summaries: {n} (limit {args.limit}, ≤ {args.max_bytes} B)")
    return 0

def cmd_places(args) -> int:
    from . import config as cfgmod
    from . import status as statusmod
    cfg = cfgmod.load(args.config)
    print(statusmod.places(cfg))
    return 0

def cmd_status(args) -> int:
    from . import status as statusmod
    cfg, conn = _load(args)
    print(statusmod.status(conn, cfg))
    return 0

def cmd_watch(args) -> int:
    from . import config as cfgmod
    from . import watcher
    cfg = cfgmod.load(args.config)
    watcher.run(cfg, cfgmod.data_path())
    return 0

def cmd_mcp(args) -> int:
    from . import mcp_server
    mcp_server.run()
    return 0

def cmd_prune(args) -> int:
    """Delete rows that no longer match the exclude/deny filters."""
    from . import config as cfgmod
    cfg, conn = _load(args)
    rows = conn.execute(
        "SELECT f.id, f.name, d.path FROM files f JOIN dirs d ON d.id = f.dir_id"
    ).fetchall()
    bad = []
    for r in rows:
        p = Path(r["path"]) / r["name"]
        if cfgmod.is_denied(cfg, p) or cfgmod.is_excluded(cfg, p):
            bad.append(r["id"])
    if args.dry_run:
        print(f"would prune {len(bad):,} files")
        return 0
    for i in range(0, len(bad), 500):
        chunk = [(x,) for x in bad[i:i + 500]]
        conn.executemany("DELETE FROM files WHERE id = ?", chunk)
        conn.executemany("DELETE FROM files_fts WHERE rowid = ?", chunk)
    conn.commit()
    conn.execute(
        """DELETE FROM dirs
           WHERE id NOT IN (SELECT DISTINCT dir_id FROM files)
             AND id NOT IN (SELECT DISTINCT parent_id FROM dirs WHERE parent_id IS NOT NULL)"""
    )
    conn.commit()
    print(f"pruned {len(bad):,} files")
    return 0

def cmd_hook(args) -> int:
    """pre_llm_call shell hook: read stdin JSON, emit {"context": ...} or nothing."""
    import json
    import sys
    try:
        sys.stdin.read()
    except Exception:
        pass
    try:
        from . import config as cfgmod
        from . import db as dbmod
        from . import delta as deltamod
        conn = dbmod.ensure(cfgmod.data_path())
        text = deltamod.get_delta(conn, "hermes", args.cap)
        conn.close()
    except Exception as e:  # never break the agent turn
        print(f"atlas hook: {e}", file=sys.stderr)
        return 0
    if text:
        print(json.dumps({"context": "Atlas — filesystem changes since the last turn:\n" + text}))
    return 0

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="atlas", description="Token-budgeted filesystem map for agents")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="write the manifest and create the index")
    s.add_argument("--force", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_init)

    s = sub.add_parser("index", help="walk the roots and build the index")
    s.add_argument("--root", action="append", help="limit to a root (repeatable)")
    s.add_argument("--rebuild", action="store_true", help="drop the index first")
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_index)

    s = sub.add_parser("find", help="ranked filename search")
    s.add_argument("query")
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--in", dest="in_path", default=None)
    s.add_argument("--ext", default=None)
    s.add_argument("--include-sensitive", action="store_true",
                   help="also match secret-like names (.env, id_rsa, ...)")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--explain", dest="explain", action="store_true",
                   help="append the stored one-line summary (default)")
    g.add_argument("--no-explain", dest="explain", action="store_false",
                   help="paths only")
    s.set_defaults(explain=True)
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_find)

    s = sub.add_parser("map", help="token-budgeted terrain map")
    s.add_argument("path", nargs="?", default="")
    s.add_argument("--budget", type=int, default=0)
    s.add_argument("--depth", type=int, default=4)
    s.add_argument("--bytes", action="store_true",
                   help="show apparent size, plus allocated when they differ")
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_map)

    s = sub.add_parser("delta", help="what changed since a cursor")
    s.add_argument("--cursor", default="default")
    s.add_argument("--cap", type=int, default=8)
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_delta)

    s = sub.add_parser("peek", help="extractive summary of a file")
    s.add_argument("path")
    s.add_argument("--lines", type=int, default=15)
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_peek)

    s = sub.add_parser("places", help="named roots")
    _config_arg(s)
    s.set_defaults(func=cmd_places)

    s = sub.add_parser("scan", help="secret inventory (names; --deep reads text)")
    s.add_argument("--deep", action="store_true", help="scan text contents (values never stored)")
    s.add_argument("--limit", type=int, default=30)
    _config_arg(s)
    s.set_defaults(func=cmd_scan)

    s = sub.add_parser("audit", help="recent reads and refused secret accesses")
    s.add_argument("--limit", type=int, default=25)
    _config_arg(s)
    s.set_defaults(func=cmd_audit)

    s = sub.add_parser("recent", help="newest files first (refreshes the folder)")
    s.add_argument("--in", dest="in_path", default=None, help="folder or place name")
    s.add_argument("--since", type=int, default=1440, help="minutes (default 1440)")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--no-fresh", dest="fresh", action="store_false", default=True)
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_recent)

    s = sub.add_parser("dirs", help="directory hygiene: list, --empty, --junk, --stale")
    s.add_argument("path", nargs="?", default="")
    s.add_argument("--empty", action="store_true")
    s.add_argument("--junk", action="store_true")
    s.add_argument("--stale", type=int, default=None, metavar="DAYS")
    s.add_argument("--limit", type=int, default=30)
    s.set_defaults(func=cmd_dirs)

    s = sub.add_parser("dupes", help="duplicate files by content (size-first, cached)")
    s.add_argument("--min-size", type=int, default=1)
    s.add_argument("--max-size", type=int, default=4 << 30)
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(func=cmd_dupes)

    s = sub.add_parser("health", help="guard-rail: did the last burst stay in budget?")
    s.add_argument("--max-seconds", type=float, default=30.0)
    s.add_argument("--max-rss", type=float, default=300.0)
    s.add_argument("--notify", action="store_true")
    s.add_argument("--quiet", action="store_true")
    s.set_defaults(func=cmd_health)

    s = sub.add_parser("brief", help="one-call project briefing (what, where to start)")
    s.add_argument("path", nargs="?", default="", help="project directory (default: cwd)")
    s.add_argument("--budget", type=int, default=450)
    s.set_defaults(func=cmd_brief)

    s = sub.add_parser("grep", help="secret-gated, token-budgeted content search")
    s.add_argument("pattern")
    s.add_argument("--in", dest="in_path", default=None, help="folder or place name")
    s.add_argument("--ext", default=None)
    s.add_argument("--budget", type=int, default=600)
    s.add_argument("--limit", type=int, default=40)
    s.add_argument("-s", "--case-sensitive", action="store_true")
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_grep)

    s = sub.add_parser("projects", help="one-call index of detected projects under roots/places")
    s.add_argument("--in", dest="in_path", default=None, help="folder or place name")
    s.add_argument("--budget", type=int, default=450)
    s.add_argument("--limit", type=int, default=25)
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_projects)

    s = sub.add_parser("reconcile", help="stat-only diff with the index (no watcher)")
    s.add_argument("--root", default=None,
                   help="limit to a subtree (never deletes outside it)")
    s.add_argument("--quiet", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_reconcile)

    s = sub.add_parser("summarize", help="fill one-line summaries (reads text heads)")
    s.add_argument("--dirs", action="store_true",
                   help="summarise directories from README/INDEX/largest .md")
    s.add_argument("--in", dest="in_path", default=None)
    s.add_argument("--limit", type=int, default=2000)
    s.add_argument("--max-bytes", type=int, default=262144)
    _config_arg(s)
    s.set_defaults(func=cmd_summarize)

    s = sub.add_parser("status", help="index and daemon status")
    _config_arg(s)
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("watch", help="run the watcher daemon (foreground)")
    _config_arg(s)
    s.set_defaults(func=cmd_watch)

    s = sub.add_parser("mcp", help="run the MCP server over stdio")
    _config_arg(s)
    s.set_defaults(func=cmd_mcp)

    s = sub.add_parser("hook", help="pre_llm_call shell hook (stdin JSON -> context)")
    s.add_argument("--cap", type=int, default=6)
    _config_arg(s)
    s.set_defaults(func=cmd_hook)

    s = sub.add_parser("prune", help="drop files that no longer match the filters")
    s.add_argument("--dry-run", action="store_true")
    _config_arg(s)
    s.set_defaults(func=cmd_prune)

    return p

def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001 - CLI boundary
        print(f"atlas: {e}", file=sys.stderr)
        return 1
