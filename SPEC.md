# Atlas — Agent Terrain Map

**Status:** v0.1 specification · 2026-12-02
**Authors:** Uriel & Cally
**Scope:** local-first filesystem map for LLM agents

---

## 0. Thesis

An agent burns tokens rediscovering a filesystem it could already know. It greps,
lists, hunts, opens the wrong file, and reads 4,000 tokens to answer "where is
this?"

Atlas is a **local, permissioned, token-budgeted map of the user's home
directory**, kept fresh by a watcher, and queryable by an agent at a cost
proportional to what *changed*, not what *exists*.

Three claims define the product:

1. **The map is a view, not a dump.** It is generated on request from an index,
   under an estimated token budget (`len/4` heuristic, not a tokenizer). Index
   size never enters the prompt.
2. **Freshness is O(change).** A burst reconcile (default, every 90 min) or an
   optional kernel watcher journals changes; the agent asks
   "what changed since my last turn" and gets a delta of a few lines. Nothing
   changed → zero tokens.
3. **Defaults do the work.** On a real laptop, 1,071,758 files collapse to
   **75,956 indexed files in 17,294 folders** after the exclusion set
   (caches, Steam/flatpak runtimes, browser stores, agent caches). Those
   collapse to ~450–750 tokens of map on demand.

Positioning: Aider's repo-map and CALM map **one code repository**; LlamaFS
**organises** a folder; fsearch and Everything **search** a disk for humans.
None of them is a permissioned, token-budgeted, whole-home map for agents.
That is the gap.

---

## 1. Non-goals

- Not a search UI, not a file organiser, not a synchroniser, not a backup tool.
- Not a sandbox. Atlas *informs* the agent; it does not restrict it.
- Not a vector database. Semantic search is an optional second tier (§13).
- Not cloud. No network calls, ever, by default.

---

## 2. Architecture

```
            ┌────────────┐   events    ┌──────────────┐
  filesystem│  watcher   │────────────▶│   journal    │
            │  (atlasd)  │  debounced  │  (SQLite)    │
            └────────────┘             └──────┬───────┘
                                              │ rollups
                                        ┌─────▼──────┐
                                        │   index    │
                                        │ files/dirs │
                                        └─────┬──────┘
                  ┌───────────┬───────────┬───┴────┐
                  ▼           ▼           ▼        ▼
              atlas map   atlas find  atlas delta  atlas peek
                  └───────────┴───────────┴────────┘
                                              │
                            ┌─────────────────┼──────────────────┐
                            ▼                 ▼                  ▼
                         CLI             MCP server        Hermes skill
```

Components:

- **`atlas reconcile`** — burst refresher (default). No resident process: walk
  the roots, stat only, diff size+mtime against the index, journal
  create/write/delete, refresh the touched rollups. Measured on the reference
  laptop: **2.1 s for `~/cally`, 5.2 s for the whole home** (8.8 s CPU under the
  service's 50 % quota, 70 MB peak), scheduled every 90 min by
  `atlas-reconcile.timer` — **0.16 % of one core on average**.
- **`atlas watch`** — optional live watcher for a scoped folder. A recursive
  watch on a busy tree can enter an inotify-overflow loop: measured at **130 %
  CPU over 22 h with 12 events journaled**, which is why it is no longer the
  default. The unit is capped (`StartLimitBurst=3`, `CPUQuota=25 %`,
  `MemoryMax=256M`); enable it only for live delta on a small tree.
- **`atlas`** — CLI. Talks to the index directly (no daemon required for
  queries).
- **`atlas-mcp`** — MCP server exposing the same five tools to any agent.
- **Storage** — one SQLite database in the OS app-data directory:
  Linux `~/.local/share/atlas/atlas.db`, Windows `%LOCALAPPDATA%\Atlas\atlas.db`,
  macOS `~/Library/Application Support/Atlas/atlas.db`. WAL mode.
- **Manifest** — `atlas.toml` (§7). The only file the user edits.

---

## 3. Data model

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous  = NORMAL;

CREATE TABLE dirs (
  id          INTEGER PRIMARY KEY,
  parent_id   INTEGER REFERENCES dirs(id),
  path        TEXT NOT NULL UNIQUE,     -- absolute, normalised
  name        TEXT NOT NULL,
  depth       INTEGER NOT NULL,
  file_count  INTEGER DEFAULT 0,        -- rollup, maintained on event
  total_bytes INTEGER DEFAULT 0,
  newest_mtime INTEGER,
  summary     TEXT,                     -- lazy, extractive (§5.4)
  is_place    INTEGER DEFAULT 0,
  access_count INTEGER DEFAULT 0,
  last_access INTEGER,
  score       REAL DEFAULT 0            -- cached frecency, recomputed on access
);

CREATE TABLE files (
  id           INTEGER PRIMARY KEY,
  dir_id       INTEGER NOT NULL REFERENCES dirs(id),
  name         TEXT NOT NULL,
  ext          TEXT,
  size         INTEGER,
  mtime        INTEGER,
  mtime_ns     INTEGER,
  alloc_bytes  INTEGER,                -- st_blocks*512; differs on sparse files
  inode        INTEGER,
  content_hash TEXT,                    -- nullable; computed lazily
  summary      TEXT,                    -- nullable; extractive, cached
  access_count INTEGER DEFAULT 0,       -- agent + user reads
  last_access  INTEGER,
  UNIQUE (dir_id, name)
);

CREATE TABLE events (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  ts      INTEGER NOT NULL,
  source  TEXT NOT NULL,               -- fs | app | git | manual
  op      TEXT NOT NULL,               -- create|write|delete|move|install|remove
  path    TEXT NOT NULL,
  dir_id  INTEGER,
  size    INTEGER,
  mtime   INTEGER
);

CREATE TABLE apps (                    -- installed-software inventory
  name    TEXT PRIMARY KEY,
  version TEXT,
  source  TEXT,                        -- pacman|flatpak|winget|msix|brew
  path    TEXT,
  seen_at INTEGER
);

CREATE TABLE places (
  name TEXT PRIMARY KEY,               -- 'downloads', 'factures'
  path TEXT NOT NULL,
  note TEXT                            -- one line, shown in the map
);

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);

CREATE INDEX events_ts   ON events(ts);
CREATE INDEX files_dir   ON files(dir_id);
CREATE INDEX files_mtime ON files(mtime DESC);
CREATE INDEX dirs_parent ON dirs(parent_id);

-- filename search; trigram tokenizer adds substring/fuzzy matching at ~3x size
CREATE VIRTUAL TABLE files_fts USING fts5(
  name, tokenize = 'unicode61'
);
```

**Size estimate:** 300k files × ~180 bytes/row ≈ 55 MB, plus FTS ≈ 40 MB.
Acceptable for a local index.

**Cursors.** `meta` holds named cursors: `cursor:hermes`, `cursor:cli`,
`cursor:<agent-id>`. A cursor is the last `events.id` consumed. Cursors are
per-consumer so two agents do not steal each other's deltas.

---

## 4. Change detection

### 4.1 Backends

| OS      | Primary                                   | Optional fast path       |
|---------|-------------------------------------------|--------------------------|
| Linux   | inotify (recursive, one watch per dir)    | fanotify (`FAN_FS`)      |
| Windows | `ReadDirectoryChangesW` (recursive buffer)| USN journal (needs admin)|
| macOS   | FSEvents                                  | —                        |

Python `watchdog` wraps all three (ReadDirectoryChangesW / inotify / FSEvents).
A **Watchman adapter** is supported behind `backend = "watchman"` for very large
trees; Watchman is battle-tested at millions of files and answers `since`
queries natively.

**Watch budget.** inotify needs one descriptor per directory. Measured on the
reference laptop: 38,963 watched dirs against a 524,288 limit — comfortable.
On stock systems with the 8,192 default, `atlas init` raises
`fs.inotify.max_user_watches` via a documented sysctl drop-in and says so.

### 4.2 Event pipeline

```
kernel event
  → (1) path filter        exclude-globs, hidden-file policy, deny list
  → (2) coalescer          2 s quiet window per directory; keep last op per path
  → (3) journal insert     source='fs', op, path, size, mtime
  → (4) rollup update      dirs.file_count / total_bytes / newest_mtime
```

Events for excluded paths are dropped **before** insertion, so the journal does
not grow with `node_modules` churn.

**Debounce rationale:** an editor saving a file often emits 3–6 events
(tmp, rename, chmod). The coalescer keeps one `write` per path per 2 s window.
SQLite in WAL handles the write rate of a normal workstation without batching;
batching is a LATER optimisation only if measured necessary.

### 4.3 Git-aware indexing

For directories that contain `.git`, Atlas trusts the repository's own ignore
semantics: `git ls-files -co --exclude-standard` gives the authoritative set of
tracked + untracked-but-not-ignored files. This removes `node_modules`, build
outputs, and editor caches **without** maintaining a parallel ignore list, and
it is exactly the set a coding agent cares about. `.gitignore` is watched too, so
adding a rule re-indexes the repo.

### 4.4 App installs

`source='app'` events come from package-manager hooks:

- Arch/CachyOS: `pacman` `PostTransaction` alpm hook
- Debian/Ubuntu: `DPkg::Post-Invoke`
- flatpak: `flatpak` `post-install` trigger or a periodic diff
- Windows: `winget list --output json` diff at idle
- macOS: `brew list` diff

The `apps` table is a cheap flat list. It answers "what is installed / where does
this binary live" without indexing `/usr`.

### 4.5 Freshness SLO

An event is queryable through `atlas delta` within **2 s** of the write, and
through `atlas find` within **200 ms**. Measured in the benchmark (§10).

---

## 5. The map

### 5.1 What a node shows

One line per directory:

```
name/            file_count  types · git? · heat · "summary"
```

- `name/` — relative, stable
- `file_count` — rollup, ground truth
- `types` — top 2–3 extensions by count (code vs. docs vs. media)
- `heat` — `hot | warm | cold` from frecency (§5.2)
- `summary` — extractive, one line; absent if never touched

### 5.2 Ranking (frecency)

```
score(d) = 0.35 · frecency(d)      # decayed access count, half-life 14 d
         + 0.25 · recency(d)       # newest mtime vs now, log-scaled
         + 0.20 · is_place(d)      # named place → always surfaced
         + 0.10 · code_ratio(d)    # fraction of code files
         + 0.10 · git_activity(d)  # commits in last 30 d
```

Weights live in the manifest and are tunable without code changes. Agent reads
(`atlas peek`, `atlas read`) increment `access_count`; user reads through the
CLI count half, so the map learns what the *agent* needs without ignoring you.

### 5.3 Budget allocator

Hard cap `--budget` in tokens (default 800). Pseudocode:

```
budget ← B
emit places line                          # fixed cost, ~40 tokens
frontier ← children(root), sorted by score desc
for each dir on frontier:
    line_cost ← estimate tokens for this dir at current depth
    if budget − line_cost < keep_floor: break
    emit line; budget −= line_cost
    if dir is expanded (score share × B > 2 × child_line_cost):
        recurse into children at depth+1
    else:
        collapse: "…N items, last touched X ago"   # one line
```

Properties:

- **Deterministic** ordering (score, then name) → the output is diff-stable and
  cache-friendly.
- **Bounded** — the map can never exceed `B`, regardless of corpus size.
- **Zoomable** — `atlas map ~/AI/PROJETS --budget 400` re-roots and re-budgets.
- **Dated** — map and brief print the index age; find adds the same warning when
  the index is stale. Older than 2 h (the timer missed a beat) prints
  `⚠ index is … old — run atlas reconcile` instead of a quiet lie. Deleted
  files stay visible until a burst; say so.
- **Sized** — `--bytes` shows apparent size per directory, plus allocated size
  when the two differ by >1 % (sparse `.raw`/VM images). `total_bytes` alone is
  apparent and lies about disk.
- **Hygiene is deterministic** — `dupes` groups by size, hashes only collisions,
  caches on the row and reports lost bytes; `dirs --empty/--junk/--stale` are
  SQL predicates, never "this looks useless". No deletion, ever.
- **Cold pruning** — subtrees untouched for >180 d and never accessed collapse
  to a single line by default (`--include-cold` to expand).

### 5.4 Summaries

Extractive by default, in this order:

1. first non-empty line (skipping front-matter / licence headers),
2. markdown headings or code symbol signatures (tree-sitter, cached),
3. file type + size if nothing else is useful.

Computed **lazily**, only for files or dirs the agent actually peeks at, and
only once per `(path, content_hash)`. An optional LLM summary pass exists behind
`summaries = "llm"` in the manifest, and is off by default. Extractive never
hallucinates; that is why it is the default.

Implemented in `atlas/summarize.py` and stored in `files.summary` (with
`content_hash`); the row is invalidated to `NULL` on any size/mtime change, so a
summary never outlives the content it describes. Three ways in:

- `peek` fills it for free (the file is already open);
- `atlas summarize [--in PATH] [--limit N]` backfills text heads (≤ 256 KB,
  denied and secret-like paths skipped, one audit row);
- `find` appends `— summary` to each result by default (`--no-explain` for
  paths only).

Binaries get type + size (`PDF · 240 KB`, `PyTorch · 1.4 GB`) without reading
the content. Secret-like paths never get a summary.

### 5.5 Cache-friendly injection

The agent's prompt is assembled in two parts:

```
[ STABLE PREFIX ]   places line + top-level map (~150–300 tokens, rarely changes)
[ VOLATILE SUFFIX ] delta for this turn (~0–150 tokens)
```

Providers cache stable prefixes (DeepSeek cache reads at $0.027/M; OpenRouter
exposes the same). Keeping the map first and the delta last maximises prefix
cache hits, which is a second-order token saving on top of the map itself.

---

## 6. The delta

```
atlas delta --since cursor:hermes [--cap 8]
```

Output, grouped by directory, capped:

```
3 files changed in ~/AI/PROJETS/atlas (SPEC.md, schema.sql, +1)
1 installed: obsidian (flatpak)
cursor → 18443
```

Rules:

- **Empty delta emits nothing.** The hook appends nothing to context.
- Aggregate beyond 3 paths in a directory: `N files changed in D`.
- Beyond `--cap` lines: one summary line + a pointer (`atlas delta --since N`).
- The hook is registered in the Hermes skill and calls `delta` once per turn,
  then advances the cursor. Cost is proportional to change, not corpus.

---

## 7. Places, manifest, permissions

```toml
# atlas.toml
version = 1

[roots]
home    = { path = "~",              mode = "watch" }   # default
# extra illustrative roots
# projets = { path = "~/AI/PROJETS",  mode = "watch" }
# archive = { path = "~/Archives",   mode = "map-only" }

[exclude]
dirs  = ["node_modules", ".git", ".cache", ".venv", "venv", "__pycache__",
         ".npm", ".cargo", ".rustup", ".gradle", ".m2", "target", "dist",
         "build", "bin", "obj", ".vs", ".idea", ".next", "AppData",
         "Library/Caches", ".Trash", "Trash", ".snapshots",
         # caches, browser/Electron stores, game runtimes
         "Cache", "Cache_Data", "CachedData", "Code Cache", "GPUCache",
         "ShaderCache", "DawnCache", "htmlcache", "blob_storage",
         "Service Worker", "Partitions", "appstream", "steamapps",
         "steamrt64", "compatdata", "shadercache", ".curator_backups",
         "node-compile-cache"]
globs = ["*.tmp", "*.swp", "*.pyc", "~$*", "Thumbs.db", ".DS_Store",
         "*/.local/share/Steam*", "*/.local/share/flatpak*",
         "*/.local/share/umu*", "*/.local/share/uv*",
         "*/.config/mozilla*", "*/.hermes/cache*",
         "*/.hermes/installs*", "*/.hermes/tools*"]

[deny]                                  # never indexed, never summarised
paths = ["~/.ssh", "~/.gnupg", "~/.secrets", "~/.password-store",
         "~/.config/BraveSoftware", "~/.config/google-chrome",
         "~/.mozilla", "~/.config/mozilla", "~/.var/app/*/config/*auth*"]

[places]
downloads = { path = "~/Downloads",  note = "recent drops" }
documents = { path = "~/Documents",  note = "long-term" }
desktop   = { path = "~/Desktop",    note = "" }
projets   = { path = "~/AI/PROJETS",  note = "active code" }
# user-labelled, e.g.
# factures = { path = "~/Documents/factures", note = "invoices" }

[map]
budget        = 800
cold_days     = 180
half_life_days = 14

[summaries]
mode = "extractive"        # extractive | off | llm
```

Rules:

- `mode = "watch"` indexes and watches; `"map-only"` indexes once and refreshes
  daily; `"deny"` is implicit for `[deny].paths`.
- The agent may **read** the manifest but may not expand roots silently.
  Roots are edited by the user only (`atlas allow` is designed, not implemented
  in v0.1).
- **OneDrive / known-folder redirection** (Windows): detect the actual
  Documents/Desktop locations from `%USERPROFILE%` and `%OneDrive%`; never
  assume `~/Documents` exists.
- **Zero-config install:** `atlas init` writes this manifest with OS-appropriate
  defaults. It does **not** install a daemon: the burst timer ships in
  `packaging/systemd/` and the user enables it (90 min).

---

## 8. Security and privacy

Threat model: the index itself is sensitive — **filenames leak** (client names,
project names, "divorce-final.pdf"). Treat the database as confidential.

- File mode `0600`, directory `0700`.
- No network code in the daemon or CLI. No telemetry.
- The journal stores **paths and operations only**, never contents.
- Deny list is applied before indexing; `prune` removes rows that no longer
  match the filters (`atlas forget` is designed, not implemented in v0.1),
  events, FTS entries, and summaries for that subtree.
- Every content read (`peek`, `brief`) goes through one gated primitive:
  no symlink (including parents), no denied path, no secret-like name,
  `O_NOFOLLOW` at open. A new feature cannot "forget" one of the three checks.
- Only one reconcile runs at a time (flock on `atlas.db.reconcile.lock`):
  timer, manual run and `recent --fresh` cannot race.
- **Secret gate, three layers by cost:**
  1. *Names* — `atlas scan` matches every indexed path against secret patterns
     (`.env`, `id_*`, `*.pem`, `credentials*`, `Cookies`, …). It reads nothing;
     the inventory is a list of blocked paths.
  2. *Reads* — `peek` refuses a secret-like path and writes the attempt to the
     `audit` table (time, tool, rule). `atlas audit` answers "did an agent try
     to read my keys?" with a timestamped list.
  3. *Contents* — `atlas scan --deep` (opt-in) reads text files ≤ 1 MB and
     matches key shapes (AWS, GitHub, `sk-…`, PEM, JWT, assigned secrets);
     only the rule name is stored, never the value.
- A secret-like name is hidden from `find` by default (`--include-sensitive`
  shows it); denied paths never enter the index at all.
- The deny list alone is not enough: a project `.env` outside the denied roots
  is caught by the name rules, not by the path filter. Both always run.
- Optional at-rest encryption is LATER (§13); not a v1 promise.
- The benchmark's real task files live in `bench/tasks.local/` and are
  git-ignored; the public repo ships synthetic fixtures only.

---

## 9. Interface

### 9.1 CLI

| Command | Cost | Purpose |
|---|---|---|
| `atlas map [path] [--budget N] [--depth N] [--bytes]` | ≤ N tokens | terrain view; `--bytes` shows apparent + allocated |
| `atlas brief [path]` | ≤ 450 | project briefing: docs, entries, layout, langs, git, recent |
| `atlas find <query> [--in place] [--ext ...] [--limit 20] [--no-explain]` | ≤ 250 | ranked paths + one-line summary |
| `atlas recent [--in place] [--since MIN] [--limit N]` | ≤ 200 | newest files first (refreshes the folder) |
| `atlas summarize [--in PATH] [--limit N] [--dirs]` | — | backfill one-line summaries (files, or dirs from README/INDEX) |
| `atlas dupes [--min-size B] [--max-size B] [--limit N]` | — | duplicate sets by content, size-first, cached hashes |
| `atlas dirs [PATH] [--empty] [--junk] [--stale DAYS]` | — | directory hygiene, deterministic signals only |
| `atlas peek <path> [--lines 15]` | ≤ 300 | extractive summary (secret-gated) |
| `atlas scan [--deep]` | — | secret inventory: names, then contents |
| `atlas audit [--limit 25]` | — | recent reads / refused secret accesses |
| `atlas delta [--cursor CURSOR] [--cap 8]` | ≤ 200 | what changed |
| `atlas places` | ≤ 80 | named roots |
| `atlas reconcile [--root PATH]` | — | stat-only diff, journals changes |
| `atlas status` | ≤ 20 | freshness, index size, last event |

Every command prints a footer `(tokens: N)` so the agent can self-budget.

### 9.2 MCP

Tools mirror the CLI exactly: `atlas_map`, `atlas_find`, `atlas_peek`,
`atlas_delta`, `atlas_places`, `atlas_status`. `atlas_read` is deliberately
**not** exposed — the agent already has a file reader.

### 9.3 Hermes skill

`atlas` skill with: the manifest contract, the per-turn delta hook, and the
rule "call `find`/`map` before `read`; never `find` the whole disk".

---

## 10. Token economics and benchmark

### 10.1 Arms

- **A — naive:** `ls`, `find`, `grep`, `read`. The current reality.
- **B — find:** `atlas find` + `read`.
- **C — map + find:** `atlas map` + `atlas find` + `read`.
- **D — full:** C + injected delta each turn.

### 10.2 Metrics (per task, per arm, per seed)

`input_tokens`, `output_tokens`, `tool_calls`, `wall_ms`, `accuracy`
(path/answer correct), `regret` (files opened that were not ground truth),
`cost_usd`.

### 10.3 Acceptance targets (v0.1)

| Metric | Target |
|---|---|
| input tokens per task vs. A | **−40 % — not met.** Blind 3-seed series (30 tasks): **+10,8 %** (C costs more), accuracy equal 26/30. The earlier −45,9 % came from a biased series (tasks selected where Atlas was already exact); see §10.4 |
| accuracy vs. A | **≥ 95% of A's, never worse by >2 pts** — met in aggregate (26/30 vs 26/30), but 8/10 vs 8/10 on two seeds |
| `find` p50 latency @ 300k | **≤ 150 ms** |
| `delta` p50 latency | **≤ 30 ms** |
| map p50 | **≤ 50 ms** |
| reconcile CPU per burst | **≤ 15 s CPU** (measured: 12 s at 71k files; grows with corpus) |
| reconcile RSS | **≤ 300 MB** (measured: 185 MB peak at 71k; O(files) — 300k is **not proven**) |
| freshness | stat-diff every **90 min**, or on demand (`atlas reconcile`) |

The v0.1 honest claim is **structure, bounded freshness, and a secret gate** — not
token savings. Do not market a token reduction until a blind, multi-seed series
shows one.

If the token reduction is real but accuracy drops, the ranking weights are wrong
— tune, do not ship.

---

## 11. Parallel test protocol

The benchmark is designed so that several agents can run arms concurrently.

### 11.1 Task file

```yaml
# bench/tasks.sample/find-vault.yaml
id: find-vault
prompt: "Where do my Obsidian notes live? Give me the path."
root: ~
expected_paths: ["~/Documents/Obsidian Vault"]
max_turns: 6
notes: "filename-only answer is acceptable"
```

### 11.2 Runner

```
bench/run.py --arm {A,B,C,D} --task <id> --model <slug> --seed <n>
            --out bench/runs/<arm>/<task>-<seed>.json
```

Each run starts with a **fresh context** (no memory, no skills, no conversation
history) and only the tools of its arm. Same system prompt for every arm; the
only variable is the toolset. Temperature 0 where supported; otherwise 3 seeds.

### 11.3 Concurrent execution

Runs are independent processes; `run.py` writes one JSON per `(arm, task,
seed)` and never shares state. N agents can each take a disjoint slice of
`(arm, task)` pairs. **Coordination rule:** one agent per arm; no two agents
write to the same `bench/runs/<arm>/` directory.

### 11.4 Aggregation

```
bench/report.py bench/runs/* → markdown table + totals
```

Report per arm: mean ± sd for every metric, paired delta vs. A per task, and
total cost. Unflattering results go in the report too.

### 11.5 Public vs. private

- `bench/tasks.sample/` — synthetic fixtures, shipped with the repo.
- `bench/tasks.local/` — real paths on Uriel's machine, **git-ignored**, never
  published.

---

## 12. Milestones

| # | Deliverable | Acceptance |
|---|---|---|
| M0 | spec, manifest schema, SQLite schema | reviewed |
| M1 | `atlasd` journal + `atlas delta` | freshness ≤ 2 s |
| M2 | indexer + `atlas find` + `atlas status` | find ≤ 150 ms @ 300k |
| M3 | map + places + budget allocator | map ≤ 800 tokens, ≤ 50 ms |
| M4 | MCP server + Hermes skill + delta hook | MCP done and tested; delta hook next |
| M5 | benchmark + report | acceptance targets met |
| M6 | Windows watcher (USN optional), packaging, docs | works on a fresh Windows box |

M1–M3 are the proof. Nothing else ships until those three are measured.

---

## 13. Open decisions and risks

1. **Language.** v1 in Python (`uv` install, `watchdog`, stdlib `sqlite3`) for
   speed of iteration and MCP compatibility. The hot paths (indexer, map) can
   move to Rust later if the daemon overhead target is missed. Watch: Python
   RSS at 300k files.
2. **Embeddings.** Explicitly out of v1. Filename + path FTS + frecency covers
   "where is X" at zero marginal cost. A semantic tier over *summaries only*
   (local model, opt-in) is v2.
3. **Watchman dependency.** Optional backend; not required to install.
4. **USN journal on Windows.** The "instant index" path Everything uses; needs
   admin and NTFS-specific code. Deferred to M6.
5. **Name collision.** "Atlas" is crowded (maps, robotics, data tools).
   Check npm/PyPI/GitHub before publishing; fallback `agent-atlas` / `atlas-fs`.
6. **Antivirus/EDR.** A recursive watcher on Windows may be flagged. Document,
   and offer a signed installer or a known-folder-only default.
7. **Frecency pollution.** A loop of agent reads can inflate a directory. Cap
   per-turn increments and decay aggressively (14 d half-life).

### Rejected designs (and why)

| Rejected | Why |
|---|---|
| Static map file regenerated on change | churns, goes stale between regenerations, writes cost tokens |
| Polling the filesystem each turn | O(files) cost, exactly the thing we're removing |
| Whole-disk indexing (`/`) | 95% noise, root-owned, static; system layer is an `apps` list instead |
| Embedding everything upfront | costly, stale, and unnecessary for "where is X" |
| Injecting the full map every turn | defeats the budget; only the stable prefix + delta go in |
| Summarising all 300k files | token-burning nonsense; lazy and extractive only |

---

## 14. Appendix — example outputs

**Map**

```
# ~/  ·  301,664 files · 38,963 dirs · fresh
places: downloads · documents · desktop · projets
~/AI/PROJETS/      1,204 files  code(TS,PY,CS)  hot   "active work"
  Aegis/            314  TS·Next  hot   .git
  NERV/              96  C#·dotnet  warm .git
  atlas/             12  MD·PY  new
  PACT/             140  TS  warm  .git
~/ecole/          8,410 files  PDF·DOCX  warm  "EFREI"
~/Downloads/      1,932 files  PDF·ZIP  hot   "recent drops"
~/Documents/     12,004 files  mixed  cold  (collapsed)
```

**Delta**

```
3 files changed in ~/AI/PROJETS/atlas (SPEC.md, schema.sql, +1)
1 installed: obsidian (flatpak)
cursor → 18443
```

**Find**

```
~/Documents/factures/mars-2026.pdf   92%  name
~/Downloads/facture_mars.pdf         71%  name
```

**Peek**

```
~/AI/PROJETS/atlas/SPEC.md · 412 lines · MD
# Atlas — Agent Terrain Map
0. Thesis · 1. Non-goals · 2. Architecture · 3. Data model · …
(tokens: 87)
```
