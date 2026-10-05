-- Persist typed task authority on the canonical task row.
-- These fields were previously present only in the in-memory protocol object
-- (or partially reconstructed from legacy metadata), so a durable restart
-- could execute a weaker reconstruction than the admitted task.

ALTER TABLE tasks ADD COLUMN execution_plan TEXT;
ALTER TABLE tasks ADD COLUMN work_intent TEXT;
