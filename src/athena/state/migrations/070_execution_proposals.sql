-- AVI-R88-012: durable proposal-to-execution correlation.
-- The integration (Aviarchy) registers each proposal it admitted against
-- the Athena task that originated it, BEFORE outcomes may be ingested.
-- Outcome ingestion resolves this exact relationship: an outcome
-- directed at an unrelated task or proposal is refused, even when the
-- supplied task id exists.

CREATE TABLE IF NOT EXISTS execution_proposals (
    proposal_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    execution_id TEXT,
    admitted_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_execution_proposals_task
    ON execution_proposals(task_id);
