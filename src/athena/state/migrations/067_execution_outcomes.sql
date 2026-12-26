-- Durable, idempotent ingestion of external-execution outcomes (AVI-R87-012).
-- One row per delivery identity: an identical redelivery returns the original
-- receipt; conflicting reuse of an outcome identity under different content
-- is refused. The outcome is bound to its originating task, so Athena's
-- conversational context can consume it through the task it proposed.

CREATE TABLE IF NOT EXISTS execution_outcomes (
    outcome_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    proposal_id TEXT,
    execution_id TEXT,
    disposition TEXT NOT NULL,
    summary TEXT,
    evidence TEXT NOT NULL DEFAULT '[]',
    artifacts TEXT NOT NULL DEFAULT '[]',
    content_digest TEXT NOT NULL,
    received_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_execution_outcomes_task
    ON execution_outcomes(task_id);
