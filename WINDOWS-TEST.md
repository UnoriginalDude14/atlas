# Atlas on Windows — first test

Atlas v0.1.0 has **never been run on Windows**. You are the first. The goal is
not to make it work — it is to find out what breaks, with enough detail to fix
it. Failures are the expected result; a clean run is a bonus.

## What you need

- Windows 10 or 11
- Python ≥ 3.11 (`python --version`)
- git
- Optional but recommended: [uv](https://docs.astral.sh/uv/)

Start with **one folder**, not the whole drive. Indexing `C:\Users\you` is fine
only if OneDrive and node_modules are not underneath.

## Install (PowerShell)

```powershell
git clone https://github.com/UnoriginalDude14/atlas.git
cd atlas
uv sync
uv run atlas init
uv run atlas index --root "$HOME\Documents"
```

`atlas init` writes a manifest; `index` only scans the given folder. If the
index is empty, try `--root "$HOME"` and report how long it took.

## Smoke test — run each, note the output and the time

```powershell
uv run atlas status
uv run atlas find <name-of-a-file-you-know> --limit 5
uv run atlas map <a-project-folder> --budget 250
uv run atlas peek <a-text-file>
uv run atlas delta
```

Expected: `find` prints paths with a confidence and a one-line summary; `map`
prints a small tree with file counts; `peek` prints the first lines; `delta`
prints nothing on a fresh install.

The most likely bug is **path separators**: Atlas stores `/` internally and
Windows hands out `C:\...`. If `find --in` or `map C:\...` returns nothing, that
is the bug — send the exact command.

## Watcher

```powershell
# terminal 1
uv run atlas watch
# terminal 2 — create a file in the indexed folder, wait 2 seconds
uv run atlas delta
```

Expected: `delta` shows the new file, then `Ctrl-C` the watcher. If the watcher
prints a traceback, send it whole.

## Cold check (the 7-day test)

Today:

```powershell
uv run python bench/coldcheck.py snapshot
```

It writes `bench/coldcheck.local.json` with 10 file paths. Use the machine
normally for a week (create, rename, move, delete files), then:

```powershell
uv run python bench/coldcheck.py verify
```

and send us the `x/10` number plus any MISS lines.

## What to send back

1. Windows version and `python --version`.
2. The exact command and the **full traceback** for anything that fails.
3. `atlas status` output.
4. Rough timings for `find` and `map`.
5. Whether the watcher saw a created file within ~2 seconds.
6. The cold-check result after 7 days.

No secrets, no personal documents. Filenames, counts and error text are enough.

## Known risks

- Path separators and drive letters (see above).
- OneDrive / antivirus can lock files mid-scan; report, don't fight it.
- Indexing a whole drive is slow by design; scope it.
- The hook integration (`hermes hooks`) is optional; test the CLI first.
