CREATE TABLE IF NOT EXISTS checkpoint_refs (
    checkpoint_id TEXT PRIMARY KEY,
    refcount INTEGER NOT NULL DEFAULT 0,
    owners TEXT NOT NULL DEFAULT '[]',
    terminal_state TEXT,
    created_at TEXT,
    last_used_at TEXT
);
