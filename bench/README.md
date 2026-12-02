# Benchmark

The benchmark answers one question: **does Atlas reduce the tokens an agent
spends to find things, without making it wrong?**

## Arms

- `A` — naive: `ls`, `find`, `grep`, `read`
- `B` — `atlas find` + `read`
- `C` — `atlas map` + `atlas find` + `read`
- `D` — `C` plus the per-turn `atlas delta`

## Tasks

One JSON (or YAML) file per task in `tasks.sample/` (public fixtures) or
`tasks.local/` (real paths, git-ignored):

```json
{
  "id": "find-vault",
  "prompt": "Where do my Obsidian notes live? Give me the path.",
  "root": "~",
  "expected_paths": ["~/Documents/Obsidian Vault"],
  "max_turns": 6
}
```

## Running

`bench/run.py` currently loads and validates the tasks (`--list`). The model
loop lands with milestone M5; it will write one JSON per
`(arm, task, seed)` into `bench/runs/`.

## Aggregating

`bench/report.py` reads `bench/runs/**/*.json` and prints a table of tokens,
tool calls, accuracy, latency and cost per arm.
