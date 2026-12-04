# Atlas

A **token-budgeted, permissioned map of your filesystem** for LLM agents.

An agent burns tokens rediscovering a disk it could know. Atlas indexes your home
directory, keeps a local SQLite index, and answers five cheap questions:

| Command | What it returns |
|---|---|
| `atlas map` | a terrain view under an estimated token budget (default 800); `--bytes` adds apparent + allocated size |
| `atlas brief` | one call: docs, entry points, layout, langs, deps, git, recent (≤ 450 tok) |
| `atlas find` | ranked paths, never file contents |
| `atlas delta` | what changed since your last turn (O(change), not O(files)) |
| `atlas peek` | an extractive summary before you open the file |
| `atlas dupes` | duplicate files by content: size groups, hashes only on collisions, cached |
| `atlas dirs --empty --junk --stale N` | deterministic directory hygiene, no guessing |
| `atlas places` | named roots — `downloads`, `projets`, `factures` |

Local-first. No network. Secrets denied by default. Your repo's `.gitignore` is
respected on git trees, so `node_modules` never enters the index.

## Status

**v0.1, working.** Journal, indexer, `find` (ranked, one-line summaries by
default),
`map` (token-budgeted, subtree counts), `delta`, `peek`, `places`, `status`,
`scan`/`audit` (secret gate), `summarize`, `prune`, `recent` (newest first,
refreshes the folder), `reconcile` (burst refresh,
systemd timer every 90 min), an optional scoped watcher, the MCP server, the
per-turn Hermes hook. 36 tests.
Windows has never been run: see [WINDOWS-TEST.md](WINDOWS-TEST.md).
Next: Windows watcher, `atlas grep`, cold re-run.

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

`atlas mcp` speaks MCP over stdio. Tools: `map`, `find`, `peek`, `delta`,
`places`, `status`.

Hermes:

```bash
printf 'y\n' | hermes mcp add atlas --command atlas --args mcp
```

Then `/reload-mcp` (or a new session) exposes `mcp_atlas_map`,
`mcp_atlas_find`, `mcp_atlas_peek`, `mcp_atlas_delta`, `mcp_atlas_places`,
`mcp_atlas_status`.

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
