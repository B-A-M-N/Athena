CREATE TABLE IF NOT EXISTS generated_active_families (
    scope TEXT NOT NULL,
    owner TEXT NOT NULL,
    family_id TEXT NOT NULL,
    capability_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(scope, owner, family_id)
);
