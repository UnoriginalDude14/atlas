# Tester Atlas on your own machine

Atlas is a local index of your filesystem for LLM agents. It answers "what is
this project, where do I start, what changed" without reading your files into a
prompt. Everything stays on your disk: no network, no telemetry.

The test takes ~20 minutes. What I need back is at the bottom.

## 1. Install

Prerequisites: [uv](https://docs.astral.sh/uv/) and git.

```bash
git clone https://github.com/UnoriginalDude14/atlas
cd atlas
uv sync
```

## 2. Index once

```bash
uv run atlas init      # writes ~/.config/atlas/atlas.toml, indexes the home
uv run atlas status    # files, dirs, last event
```

Expect a few seconds to a minute depending on your disk. Secrets (`.ssh`,
`.gnupg`, `.env`, keys) are excluded by name before indexing.

## 3. The real test: resume a project you abandoned

Pick a project you have not opened in weeks or months. Then, with your agent
(or by hand), ask:

> What is this project, what is it built with, and which files should I open
> first?

Run the same question twice: once **without** Atlas (your agent explores
normally), once **with** it available (`atlas brief <project>` is the one call
it should use). Note for each: number of tool calls, rough time, and whether
the answer was right.

```bash
uv run atlas brief ~/path/to/that/project
uv run atlas find invoice          # ranked paths, no contents
uv run atlas recent                # newest files
uv run atlas peek ~/path/to/file   # extractive summary, secret-gated
```

## 4. What to send back

Copy this block and fill it in:

```
OS:            (Windows 11 / macOS / distro)
Python:        (uv run python -V)
Install:       worked / failed — error:
atlas init:    ... seconds, files=..., dirs=...
atlas status:  (paste)
atlas health:  (paste)
brief sample:  (paste for one project, redact client names if you like)
Resume test:   calls without=..., with=...; correct without=yes/no, with=yes/no
Anything odd:  ...
```

Send it however you prefer. Screenshots are fine.

## 5. Privacy and removal

- The index is a single SQLite file: `~/.local/share/atlas/atlas.db`
  (`%LOCALAPPDATA%\Atlas\atlas.db` on Windows), mode `0600`.
- No network code runs in the indexer or CLI. No content is stored, only names,
  sizes, dates, and a one-line extractive summary when you ask for one.
- Remove everything with `rm -rf ~/.local/share/atlas ~/.config/atlas`
  (Windows: delete `%LOCALAPPDATA%\Atlas` and `%APPDATA%\atlas`).

## Known limits (please do not report these as surprises)

- **Windows is untested.** Use `WINDOWS-TEST.md`; expect path bugs first.
- **300k files is not proven.** 71k files → 12 s CPU / 185 MB per burst.
- **`atlas watch` is experimental and off by default.** A recursive inotify
  watch on a busy tree can loop; the supported refresh is `atlas reconcile`
  every 90 min.
- **Token savings are only measured on "resume a project" tasks**: 10 projects,
  one run, −65 % input tokens, equal correctness. Any other claim is unproven.
