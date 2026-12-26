-- AVI-R88-003/004 / AVI-R89-004: atomic, exact client submission identity for
-- task intake. One row per (principal, submission identity).
--
-- AVI-R89-004: the reservation commits BEFORE the task row exists — the
-- reservation is the canonical task-admission arbitrator, so the FK to
-- tasks() must NOT constrain it. A reservation row with admitted = 0 whose
-- task never materialized is an interrupted admission: a retry adopts the
-- reserved identity and completes the creation. Only an admitted = 1 row
-- asserts a durably existing task.
--
-- Two concurrent submissions with the same identity can never create two
-- tasks: the unique (principal_id, submission_id) primary key arbitrates the
-- reservation, and the reserved task_id is the ONE task the winner creates.

CREATE TABLE IF NOT EXISTS task_submission_bindings (
    principal_id TEXT NOT NULL,
    submission_id TEXT NOT NULL,
    request_digest TEXT NOT NULL,
    task_id TEXT NOT NULL UNIQUE,
    admitted INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (principal_id, submission_id)
);

CREATE INDEX IF NOT EXISTS idx_task_submission_bindings_task
    ON task_submission_bindings(task_id);
