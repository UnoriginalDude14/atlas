# Atlas

A **token-budgeted, permissioned map of your filesystem** for LLM agents.

An agent burns tokens rediscovering a disk it could know. Atlas indexes your home
directory, keeps a local SQLite index, and answers five cheap questions:

| Command | What it returns |
|---|---|
| `atlas map` | a terrain view under an estimated token budget (default 800); `--bytes` adds apparent + allocated size |
| `atlas brief` | one call: docs, entry points, layout, langs, deps, git, recent (≤ 450 tok) |
| `atlas projects` | one-call index of all detected repos/projects with branch, language, and activity |
| `atlas find` | ranked paths, never file contents (SQL-scoped + frecency ranked) |
| `atlas grep` | secret-gated, token-budgeted content search (`rg` + Python fallback) |
| `atlas delta` | what changed since your last turn (O(change), not O(files)) |
| `atlas peek` | extractive summary + line-numbered code symbol outline before opening a file |
| `atlas dupes` | duplicate files by content: size groups, hashes only on collisions, cached |
| `atlas dirs --empty --junk --stale N` | deterministic directory hygiene, no guessing |
| `atlas places` | named roots — `downloads`, `projets`, `factures` |

Local-first. No network. Secrets denied by default. Your repo's `.gitignore` is
respected on git trees, so `node_modules` never enters the index.

## Status

**v0.1, alpha, working.** Journal, indexer, `find` (ranked, one-line
summaries by default), `map` (token-budgeted, `--bytes` shows apparent and
allocated size), `brief` (index age + directory summaries), `delta`, `peek`,
`places`, `status`, `scan`/`audit` (secret gate), `summarize` (files and
`--dirs`), `prune`, `recent`, `dupes` (size-first, hardlink-aware), `dirs
--empty/--junk/--stale`, `reconcile` (burst refresh, systemd timer every
90 min), an optional scoped watcher, the MCP server, the per-turn Hermes hook.
**72 tests.**
Windows has never been run: see [WINDOWS-TEST.md](WINDOWS-TEST.md).
Next: Windows watcher, `atlas grep`, a 300k-file load test.

## Help wanted

The most useful thing you can do is run Atlas on a project you abandoned, then
tell me what it got wrong.

- **Windows** — never executed. Follow [WINDOWS-TEST.md](WINDOWS-TEST.md) and
  send the exact command and output.
- **A real project** — follow [TESTERS.md](TESTERS.md) (20 minutes) and paste
  the feedback block into an issue.
- **A bug** — version, OS, command, output. Trim private paths before posting.
- **A patch** — open an issue first, keep it small, and leave `uv run pytest`
  green. Fork + pull request; no collaborator access needed.

There is no telemetry and there never will be. Issues, fixtures and commits
must contain **no secrets, tokens, personal data or real client files** — your
own disk only, paths redacted if you prefer.

## Install from source

```bash
git clone https://github.com/UnoriginalDude14/atlas
cd atlas
uv sync
```

Or install it as a global command:

```bash
uv tool install --editable .   # `atlas` on PATH, live source
```

Testing it on your own machine? Follow **TESTERS.md** — 20 minutes, a feedback
block to paste back, and the known limits (Windows untested, 300k files unproven).

## Quickstart

```bash
uv run atlas init          # writes ~/.config/atlas/atlas.toml and the index
uv run atlas index         # walk the roots
uv run atlas brief .       # one call: what it is, where to start, what changed
uv run atlas find invoice  # ranked paths + one-line summaries
uv run atlas recent        # newest files first
uv run atlas dupes         # duplicate content, 1.5 GB found on this laptop
uv run atlas dirs --junk   # .bak/.tmp/desktop.ini… and empty/stale folders
uv run atlas delta         # what changed since the cursor
uv run atlas reconcile     # stat-only refresh (also runs on a timer)
uv run atlas health        # guard-rail: did the last burst stay in budget?
```

## Refresh timer (Linux)

The index is refreshed by a burst, not a resident daemon: `atlas reconcile`
takes 2-5 s and runs every 90 minutes.

```bash
mkdir -p ~/.config/systemd/user
cp packaging/systemd/atlas-reconcile.* packaging/systemd/atlas-health.* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now atlas-reconcile.timer atlas-health.timer
```

`atlas watch` exists but is **experimental**: a recursive inotify watch on a
busy tree can loop on queue overflow (measured at 130 % CPU). Use it only on a
small, quiet folder, with explicit `CPUQuota`/`MemoryMax` caps and a restart
limit (no unit is shipped: the overflow loop we measured is not solved yet).

The index lives at `~/.local/share/atlas/atlas.db` on Linux,
`%LOCALAPPDATA%\Atlas\atlas.db` on Windows,
`~/Library/Application Support/Atlas/atlas.db` on macOS.

## MCP server

`atlas mcp` speaks MCP over stdio. Tools: `map`, `brief`, `projects`, `find`,
`grep`, `peek`, `delta`, `recent`, `dupes`, `dirs`, `places`, `status`.

Hermes:

```bash
printf 'y\n' | hermes mcp add atlas --command atlas --args mcp
```

Then `/reload-mcp` (or a new session) exposes `mcp_atlas_map`,
`mcp_atlas_brief`, `mcp_atlas_projects`, `mcp_atlas_find`, `mcp_atlas_grep`,
`mcp_atlas_peek`, `mcp_atlas_delta`, `mcp_atlas_recent`, `mcp_atlas_dupes`,
`mcp_atlas_dirs`, `mcp_atlas_places`, `mcp_atlas_status`.

Claude Code and any other MCP client:

```bash
claude mcp add atlas -- atlas mcp
```

## Design in one paragraph

The map is a **view**, not a dump: it is generated on demand from the index under
an estimated token budget (`len/4`), and the agent pulls it only when it needs
to. Freshness is a **stat-diff burst** (90 min by default, or `atlas reconcile`):
events are journaled, each agent keeps a cursor, so "what changed since my last
turn" costs a few lines — or nothing. The defaults do the heavy lifting: the
standard exclusions keep dependency trees and build output out of the index
(71,398 files on the development laptop). Git repositories are indexed through
`git ls-files --exclude-standard`, so the repo's own ignore rules do the work.

## Non-goals

Not a search UI, not a file organiser, not a backup tool, not a sandbox. It
informs the agent; it does not restrict it. No embeddings in v1.

## Licence

MIT.
