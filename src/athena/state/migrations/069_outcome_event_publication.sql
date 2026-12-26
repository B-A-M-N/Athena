-- AVI-R88-011: recoverable outcome-event publication.
-- `event_published` records whether the outcome's visibility event has
-- actually been committed to the durable event stream. An outcome whose
-- event append failed stays publication-PENDING: reconciliation retries
-- the publication until the event exists — an outcome must never be
-- durably stored yet permanently invisible to Athena's conversational
-- context.

ALTER TABLE execution_outcomes ADD COLUMN event_published INTEGER NOT NULL DEFAULT 0;
