#!/usr/bin/env python3
"""Atlas benchmark harness — CLI cold-start, in-process hot paths, synthetic load.

Self-contained (stdlib + `atlas` from this repo's `src/`). Run it as:

    uv run python scripts/bench.py               # everything, 100k-file scale test
    uv run python scripts/bench.py --skip-scale  # CLI cold-start + hot paths only
    uv run python scripts/bench.py --scale 20000 --runs 3 --json out.json

Sections
  1. CLI cold-start   — fresh `python -m atlas ...` subprocess per run; measures
                        interpreter start + module imports + the command itself.
  2. Hot paths        — in-process calls on the LIVE database (read-mostly),
                        connection opened once; measures function-call latency.
  3. Scale test       — synthetic N-file tree (default 100,000 = 1,000 dirs x
                        100 files) inside the scratch directory ONLY, with an
                        isolated temp SQLite DB + isolated config: full index,
                        reconcile (clean pass), reconcile (100-file delta),
                        find, map, dirs --mode list. The tree is deleted at the
                        end unless --keep is given.

The live manifest (~/.config/atlas/atlas.toml) and index
(~/.local/share/atlas/atlas.db) are never written destructively; only the
benign reads the CLI itself performs (hook cursor, audit rows).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

# Synthetic tree lives in the agent scratch dir so the live Atlas watcher never
# indexes it. Override with --scratch.
DEFAULT_SCRATCH = (
    Path.home() / ".hermes" / "profiles" / "kumagawa" / "cache" / "scratch"
    / "atlas-bench-100k"
)

PROJECTS = REPO.parent  # ~/cally/AI/PROJETS
AEGIS = PROJECTS / "Aegis"


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _ms(seconds: float) -> float:
    return seconds * 1000.0


def _stats(times: list[float]) -> dict:
    return {
        "runs": len(times),
        "min_ms": _ms(min(times)),
        "median_ms": _ms(statistics.median(times)),
        "mean_ms": _ms(statistics.fmean(times)),
    }


def _print_stats(label: str, s: dict) -> None:
    print(f"  {label:<44} min {s['min_ms']:8.1f} ms   "
          f"median {s['median_ms']:8.1f} ms   mean {s['mean_ms']:8.1f} ms   "
          f"(n={s['runs']})")


# --------------------------------------------------------------------------
# 1. CLI cold-start
# --------------------------------------------------------------------------

def cli_cases() -> list[tuple[str, list[str], Path, str]]:
    """(label, argv after `python -m atlas`, cwd, stdin text)."""
    cases: list[tuple[str, list[str], Path, str]] = [
        ("status", ["status"], REPO, ""),
        ("hook", ["hook"], REPO, "{}"),
        ("find atlas", ["find", "atlas"], REPO, ""),
    ]
    if AEGIS.is_dir():
        # `map` resolves its argument against the index's absolute paths, so the
        # project dir is passed absolute (labelled `map Aegis` as in the spec).
        cases.append(("map Aegis", ["map", str(AEGIS)], REPO, ""))
    else:
        cases.append(("map ~", ["map", "~"], REPO, ""))
    cases += [
        ("projects --in projets", ["projects", "--in", "projets"], REPO, ""),
        ('grep "def find" --in projets --ext py',
         ["grep", "def find", "--in", "projets", "--ext", "py"], REPO, ""),
    ]
    return cases


def bench_cli(runs: int) -> dict:
    print(f"\n== 1. CLI cold-start (python -m atlas, {runs} runs each) ==")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    results: dict[str, dict] = {}
    for label, argv, cwd, stdin_text in cli_cases():
        cmd = [sys.executable, "-m", "atlas", *argv]
        times: list[float] = []
        out = ""
        for _ in range(runs):
            t0 = time.perf_counter()
            proc = subprocess.run(
                cmd, cwd=str(cwd), env=env, input=stdin_text,
                capture_output=True, text=True,
            )
            times.append(time.perf_counter() - t0)
            out = (proc.stdout or "") + (proc.stderr or "")
        s = _stats(times)
        results[label] = {**s, "cmd": " ".join(argv), "output_head": out[:120]}
        _print_stats(label, s)
    return results


# --------------------------------------------------------------------------
# 2. in-process hot paths on the live DB
# --------------------------------------------------------------------------

def bench_hot(runs: int) -> dict:
    print(f"\n== 2. Hot paths, in-process on the live DB ({runs} runs each) ==")
    from atlas import config as cfgmod
    from atlas import db as dbmod
    from atlas import dirs as dirsmod
    from atlas import find as findmod
    from atlas import grep as grepmod
    from atlas import mapgen
    from atlas import projects as projectsmod

    cfg = cfgmod.load(None)
    conn = dbmod.ensure(cfgmod.data_path())
    home = str(Path.home())

    def map_aegis():
        return mapgen.build(conn, cfg, str(AEGIS), 800, 4, False)

    def map_home():
        return mapgen.build(conn, cfg, "~", 800, 4, False)

    def dirs_home():
        return dirsmod.render(conn, Path.home(), "list", 365, 30)

    def projects():
        return projectsmod.list_projects(conn, cfg, in_path=None,
                                         budget=450, limit=25)

    def grep_find():
        return grepmod.grep(conn, cfg, "def find", in_path="projets",
                            ext="py", budget=600, max_matches=40,
                            case_sensitive=False, tool="grep")

    def find_atlas():
        return findmod.find(conn, "atlas", 20)

    cases = [
        ("map Aegis", map_aegis),
        ("map ~", map_home),
        ("dirs ~", dirs_home),
        ("projects", projects),
        ('grep "def find" --in projets --ext py', grep_find),
        ("find atlas", find_atlas),
    ]
    results: dict[str, dict] = {}
    for label, fn in cases:
        times: list[float] = []
        for _ in range(runs):
            t0 = time.perf_counter()
            fn()
            times.append(time.perf_counter() - t0)
        s = _stats(times)
        results[label] = s
        _print_stats(label, s)
    conn.close()
    return results


# --------------------------------------------------------------------------
# 3. synthetic load test
# --------------------------------------------------------------------------

def build_tree(root: Path, n_files: int) -> tuple[int, int]:
    """1,000 dirs x 100 small files for n_files=100,000 (scale-independent)."""
    n_dirs = max(1, n_files // 100)
    per_dir = (n_files + n_dirs - 1) // n_dirs
    body = "atlas bench payload " + "x" * 48 + "\n"
    root.mkdir(parents=True, exist_ok=True)
    made = 0
    for d in range(n_dirs):
        dp = root / f"d{d:04d}"
        dp.mkdir(exist_ok=True)
        for k in range(per_dir):
            if made >= n_files:
                break
            (dp / f"bench{made:06d}.txt").write_text(body)
            made += 1
    return n_dirs, made


def bench_scale(scale: int, keep: bool, scratch: Path) -> dict:
    print(f"\n== 3. Synthetic load test — {scale:,} files in {scratch} ==")
    from atlas import config as cfgmod
    from atlas import db as dbmod
    from atlas import dirs as dirsmod
    from atlas import find as findmod
    from atlas import mapgen
    from atlas import reconcile as reconmod
    from atlas import indexer

    results: dict = {"scale": scale}

    # Isolation: every side path (reconcile lock, health json, watch.pause)
    # must land in scratch, never on the live atlas.db.
    scratch.mkdir(parents=True, exist_ok=True)
    os.environ["ATLAS_DB"] = str(scratch / "bench.db")

    tree = scratch / "tree"
    t0 = time.perf_counter()
    n_dirs, n_files = build_tree(tree, scale)
    t_build = time.perf_counter() - t0
    results["tree"] = {"dirs": n_dirs, "files": n_files,
                       "build_s": round(t_build, 3)}
    print(f"  tree: {n_dirs:,} dirs × {per_dir_of(n_files, n_dirs)} files "
          f"({n_files:,} files) built in {t_build:.2f}s")

    # Isolated config: empty exclude/deny so the scratch path's own name
    # ('cache') can never be filtered, live manifest untouched.
    cfg = cfgmod.load(None)
    cfg = dict(cfg)
    cfg["exclude"] = {"dirs": [], "globs": []}
    cfg["deny"] = {"paths": []}
    cfg["places"] = {}
    cfg["roots"] = {"bench": {"path": str(tree), "mode": "watch"}}
    roots = [tree]
    conn = dbmod.ensure(scratch / "bench.db")

    # -- full index -------------------------------------------------------
    t0 = time.perf_counter()
    stats = indexer.index(conn, cfg, roots, quiet=True, rebuild=True,
                          db_path=scratch / "bench.db")
    t_index = time.perf_counter() - t0
    results["index"] = {
        "seconds": round(t_index, 3),
        "files": stats["files"], "dirs": stats["dirs"],
        "files_per_sec": round(n_files / t_index, 1),
    }
    print(f"  index (full)             {t_index:8.3f} s   "
          f"{n_files / t_index:10,.0f} files/s   "
          f"(indexed {stats['files']:,} files · {stats['dirs']:,} dirs)")

    # -- reconcile, no-change pass --------------------------------------
    t0 = time.perf_counter()
    r = reconmod.reconcile(conn, cfg, roots)
    t_reclean = time.perf_counter() - t0
    results["reconcile_clean"] = {
        "seconds": round(t_reclean, 3), "walked": r["walked"],
        "added": r["added"], "changed": r["changed"], "deleted": r["deleted"],
        "files_per_sec": round(r["walked"] / t_reclean, 1),
    }
    print(f"  reconcile (no change)    {t_reclean:8.3f} s   "
          f"{r['walked'] / t_reclean:10,.0f} files/s   "
          f"(walked {r['walked']:,}, +{r['added']} ~{r['changed']} -{r['deleted']})")

    # -- 100-file delta: 50 modified + 50 added --------------------------
    delta_n = min(100, max(2, n_files // 100))
    mod_n = delta_n // 2
    add_n = delta_n - mod_n
    per = sorted(tree.glob("d*/"))
    for i in range(mod_n):
        files = sorted((per[i % len(per)]).glob("bench*.txt"))
        if not files:
            continue
        f = files[(i * 7) % len(files)]
        f.write_text(f"modified {i} " + "y" * 48 + "\n")
    for i in range(add_n):
        (per[i % len(per)] / f"added{i:04d}.txt").write_text("added\n")
    t0 = time.perf_counter()
    r = reconmod.reconcile(conn, cfg, roots)
    t_redelta = time.perf_counter() - t0
    results["reconcile_delta"] = {
        "seconds": round(t_redelta, 3), "walked": r["walked"],
        "added": r["added"], "changed": r["changed"], "deleted": r["deleted"],
        "files_per_sec": round(r["walked"] / t_redelta, 1),
        "touched": delta_n,
    }
    print(f"  reconcile ({delta_n} modified/added) {t_redelta:8.3f} s   "
          f"{r['walked'] / t_redelta:10,.0f} files/s   "
          f"(walked {r['walked']:,}, +{r['added']} ~{r['changed']} -{r['deleted']})")

    # -- find -------------------------------------------------------------
    t0 = time.perf_counter()
    rows = findmod.find(conn, "bench", limit=20)
    t_find = time.perf_counter() - t0
    results["find"] = {"seconds": round(t_find, 4), "hits": len(rows)}
    print(f"  find 'bench' (limit 20)  {t_find:8.3f} s   ({len(rows)} hits)")

    # -- map --------------------------------------------------------------
    t0 = time.perf_counter()
    text = mapgen.build(conn, cfg, str(tree), 800, 4, False)
    t_map = time.perf_counter() - t0
    results["map"] = {"seconds": round(t_map, 4),
                      "tokens": len(text) // 4}
    print(f"  map (budget 800)         {t_map:8.3f} s")

    # -- dirs --mode list -------------------------------------------------
    t0 = time.perf_counter()
    text = dirsmod.render(conn, tree, "list", 365, 30)
    t_dirs = time.perf_counter() - t0
    results["dirs_list"] = {"seconds": round(t_dirs, 4)}
    print(f"  dirs --mode list         {t_dirs:8.3f} s")

    conn.close()

    if keep:
        print(f"  --keep: synthetic tree left at {tree}")
    else:
        shutil.rmtree(scratch, ignore_errors=True)
        leftovers = scratch.exists()
        results["cleaned"] = not leftovers
        print(f"  cleanup: {'removed ' + str(scratch) if not leftovers else 'FAILED to remove ' + str(scratch)}")
    return results


def per_dir_of(n_files: int, n_dirs: int) -> int:
    return (n_files + n_dirs - 1) // n_dirs


# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bench.py", description=__doc__.split("\n")[0])
    ap.add_argument("--scale", type=int, default=100_000,
                    help="files in the synthetic tree (default 100000)")
    ap.add_argument("--skip-scale", action="store_true",
                    help="skip the synthetic load test (CLI + hot paths only)")
    ap.add_argument("--runs", type=int, default=5,
                    help="timed repetitions per CLI/hot-path case (default 5)")
    ap.add_argument("--keep", action="store_true",
                    help="keep the synthetic tree/DB after the scale test")
    ap.add_argument("--scratch", type=Path, default=DEFAULT_SCRATCH,
                    help="scratch dir for the synthetic tree")
    ap.add_argument("--json", type=Path, default=None,
                    help="also write raw results as JSON")
    args = ap.parse_args(argv)

    out = {"env": {"python": sys.version.split()[0], "repo": str(REPO)}}
    out["cli_cold_start"] = bench_cli(args.runs)
    out["hot_paths"] = bench_hot(args.runs)
    if not args.skip_scale:
        out["scale"] = bench_scale(args.scale, args.keep, args.scratch)

    if args.json:
        args.json.write_text(json.dumps(out, indent=2))
        print(f"\njson: {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
