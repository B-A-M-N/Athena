-- Monotonic lease fencing token for task ownership.
-- Every claim/reclaim increments this generation so a stale worker
-- cannot cross an effect or terminal boundary after losing ownership.

ALTER TABLE tasks ADD COLUMN claim_generation INTEGER NOT NULL DEFAULT 0;
