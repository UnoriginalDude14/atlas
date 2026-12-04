-- Atlas schema v0.1 — canonical
PRAGMA journal_mode = WAL;
PRAGMA synchronous  = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS dirs (
  id           INTEGER PRIMARY KEY,
  parent_id    INTEGER REFERENCES dirs(id),
  path         TEXT NOT NULL UNIQUE,
  name         TEXT NOT NULL,
  depth        INTEGER NOT NULL,
  file_count   INTEGER DEFAULT 0,      -- direct children
  total_bytes  INTEGER DEFAULT 0,
  newest_mtime INTEGER,
  summary      TEXT,
  is_place     INTEGER DEFAULT 0,
  access_count INTEGER DEFAULT 0,
  last_access  INTEGER,
  score        REAL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS files (
  id           INTEGER PRIMARY KEY,
  dir_id       INTEGER NOT NULL REFERENCES dirs(id) ON DELETE CASCADE,
  name         TEXT NOT NULL,
  ext          TEXT,
  size         INTEGER,
  mtime        INTEGER,
  mtime_ns     INTEGER,
  alloc_bytes  INTEGER,
  inode        INTEGER,
  content_hash TEXT,                    -- sha256 of content, only for dupes
  summary_hash TEXT,                    -- sha1[:16] of the summary source
  summary      TEXT,
  access_count INTEGER DEFAULT 0,
  last_access  INTEGER,
  UNIQUE (dir_id, name)
);

CREATE TABLE IF NOT EXISTS events (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  ts     INTEGER NOT NULL,
  source TEXT NOT NULL,                -- fs | app | git | manual
  op     TEXT NOT NULL,                -- create|write|delete|move|install|remove
  path   TEXT NOT NULL,
  dir_id INTEGER,
  size   INTEGER,
  mtime  INTEGER
);

CREATE TABLE IF NOT EXISTS apps (
  name    TEXT PRIMARY KEY,
  version TEXT,
  source  TEXT,                        -- pacman|flatpak|winget|msix|brew
  path    TEXT,
  seen_at INTEGER
);

CREATE TABLE IF NOT EXISTS places (
  name TEXT PRIMARY KEY,
  path TEXT NOT NULL,
  note TEXT
);

CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS sensitive (
  path        TEXT PRIMARY KEY,
  rule        TEXT NOT NULL,
  detected_at INTEGER NOT NULL,
  source      TEXT NOT NULL DEFAULT 'name'   -- name | content
);

CREATE TABLE IF NOT EXISTS audit (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  ts     INTEGER NOT NULL,
  tool   TEXT NOT NULL,                -- peek|find|scan|mcp
  action TEXT NOT NULL,                -- read | refused | scan
  path   TEXT NOT NULL,
  rule   TEXT,
  detail TEXT
);

CREATE INDEX IF NOT EXISTS audit_ts ON audit(ts DESC);

CREATE INDEX IF NOT EXISTS events_ts   ON events(ts);
CREATE INDEX IF NOT EXISTS files_dir   ON files(dir_id);
CREATE INDEX IF NOT EXISTS files_mtime ON files(mtime DESC);
CREATE INDEX IF NOT EXISTS dirs_parent ON dirs(parent_id);
CREATE INDEX IF NOT EXISTS files_name  ON files(name);

-- Standalone FTS: the indexer keeps it in sync.
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
  name,
  path,
  tokenize = 'unicode61'
);
