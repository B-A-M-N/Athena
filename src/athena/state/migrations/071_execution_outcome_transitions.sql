-- AVI-R89-009: monotonic execution-state transitions with immutable
-- transition identities.
--
-- An execution's outcome is a SEQUENCE of immutable transition events, not
-- one mutable row: `outcome-unknown` (an unresolved lifecycle record) may
-- legitimately be followed by a confirmed terminal transition
-- (`completed`/`failed`/`cancelled`). Each transition has its OWN
-- immutable identity (`transition_id`); an identical transition replay
-- returns the original receipt; a contradictory TERMINAL transition is
-- refused. The proposal stays unresolved until a confirmed terminal
-- transition exists.

CREATE TABLE IF NOT EXISTS execution_outcome_transitions (
    transition_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    proposal_id TEXT,
    sequence INTEGER NOT NULL,
    disposition TEXT NOT NULL,
    summary TEXT,
    evidence TEXT NOT NULL DEFAULT '[]',
    artifacts TEXT NOT NULL DEFAULT '[]',
    content_digest TEXT NOT NULL,
    received_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_execution_outcome_transitions_execution
    ON execution_outcome_transitions(execution_id, sequence);

CREATE INDEX IF NOT EXISTS idx_execution_outcome_transitions_task
    ON execution_outcome_transitions(task_id);
