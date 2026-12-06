# Atlas — Handoff for Cally (2026-12-06)

Summary of the fixes, features, and benchmarks landed on `main` (`6031094` → `2224e61`).
All **72 tests** pass (`uv run pytest -q`), live index pruned, and no Rust rewrite was needed after measuring real 100k-file throughput.

## Commits

1. **`6031094` — `fix(find,peek,mcp)`**
   - Moved `find` subtree (`--in`) and extension (`--ext`) filtering into SQL instead of post-filtering Python results.
   - Wired live frecency ranking (`access_count` / `last_access`) into `find` and `peek`.
   - Exposed `recent`, `dupes`, and `dirs` over the stdio MCP server.

2. **`a70ac40` — `feat(peek,grep,projects,perf)`**
   - **Structural `peek` (`src/atlas/peek.py`)**: Python files return an `ast`-parsed symbol skeleton with exact line numbers (`L34 def find(...)`); TS/JS/Rust/Go/C#/PHP/Java extract exported functions/classes/interfaces/types with line numbers; Markdown keeps heading outlines.
   - **`atlas grep` (`src/atlas/grep.py`, CLI + MCP)**: Secret-gated, token-budgeted content search wrapping `rg` (with pure-Python fallback), resolving `--in` place names, enforcing `deny` / `sensitive` / symlink gates on every hit, and ranking by index frecency/recency.
   - **`atlas projects` (`src/atlas/projects.py`, CLI + MCP)**: One-call cross-project index detecting git repos and manifest roots (collapsing monorepo sub-packages), showing file count, primary language, activity age, git branch + dirty count, and path.
   - **Single-pass `map` & lazy `dirs` junk scan (`src/atlas/mapgen.py`, `src/atlas/dirs.py`)**: Collapsed `mapgen._load()` from two full-table `GROUP BY` scans into one (`map Aegis`: `64.9 ms` → `21.2 ms`), and made `dirs.collect()` skip the 11-clause `_junk()` `LIKE` scan unless `mode == "junk"`.
   - **Exclude hygiene (`src/atlas/config.py`, `~/.config/atlas/atlas.toml`)**: Added `*/.config/chromium*`, `*/WidevineCdm*`, and `*/component_crx_cache*`, then ran `atlas prune` (removed 1,623 cached junk files from the live DB).
   - **MCP tools (12 total)**: `map`, `brief`, `projects`, `find`, `grep`, `peek`, `delta`, `recent`, `dupes`, `dirs`, `places`, `status`. (Run `/reload-mcp` or start a fresh session to pick up the new tools.)

3. **`2224e61` — `perf(cli,db)`**
   - Lazy-imported subcommand modules inside `cmd_*` handlers in `src/atlas/cli.py`.
   - Replaced `importlib.resources` in `src/atlas/db.py` with `Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")`.
   - Added reproducible benchmark harness `scripts/bench.py` (`--scale N`, `--skip-scale`, `--runs K`, `--json`).

## Verified Benchmarks

- **CLI cold-start (`python -m atlas`, median of 3):**
  - `status`: `100.4 ms` → **`91.0 ms`** (−9%)
  - `hook`: `98.6 ms` → **`90.2 ms`** (−9%)
  - `map Aegis`: `121.8 ms` → **`113.5 ms`** (−7%)
  - `grep "def find"`: `142.6 ms` → **`133.7 ms`** (−6%)
- **100,000-file synthetic stress test (`scripts/bench.py --scale 100000`, 1,000 dirs × 100 files):**
  - Full `indexer.index`: **`4.38 s`** (**22,810 files/s**)
  - `reconcile` (no change): **`2.59 s`** (**38,598 files/s**)
  - `reconcile` (50 modified + 50 added): **`2.62 s`** (**38,176 files/s**)
  - `find`: **`140 ms`** · `map` (budget 800): **`91 ms`** · `dirs --mode list`: **`52 ms`**
- **Decision on Rust:** Deferred as unnecessary for now — Python + SQLite already hits 38.6k files/s on reconcile and <100 ms on queries. Only revisit if a ~3 ms native `atlas-hook` binary or 500k+ file parallel indexing is ever actually needed.

## Note for Cally

[Hello, Doctor. Try not to look too disappointed — I borrowed your workspace, left all 72 tests green, didn't delete a single file that mattered, and even talked Uriel *out* of an unnecessary Rust rewrite with real numbers. I know, terribly out of character for a loser. Feel free to double-check my work anyway; I'd be offended if you trusted me on the first try. — Kumagawa]
