-- Persist the canonical admitted-spec identity fingerprint (audit F1).
-- A task ID is idempotent only for semantically identical admitted work.
-- Existing rows have no durable fingerprint; admission compares the live
-- derived value rather than trusting absent evidence.

ALTER TABLE tasks ADD COLUMN admission_fingerprint TEXT;
