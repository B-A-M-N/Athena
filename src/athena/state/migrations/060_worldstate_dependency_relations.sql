CREATE TABLE IF NOT EXISTS claim_dependencies (
    claim_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    reference TEXT NOT NULL,
    revision TEXT,
    digest TEXT,
    PRIMARY KEY (claim_id, kind, reference)
);

CREATE INDEX IF NOT EXISTS idx_claim_dependencies_lookup
    ON claim_dependencies(kind, reference);

CREATE INDEX IF NOT EXISTS idx_claim_task_status
    ON claims(task_id, status);
