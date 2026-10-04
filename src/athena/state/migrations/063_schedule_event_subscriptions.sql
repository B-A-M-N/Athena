-- Indexed schedule event subscriptions (audit item 17).
-- Replaces the per-event O(all-jobs) scan with a durable searchable index.
-- Wildcard subscriptions use event_name = '*'.

CREATE TABLE IF NOT EXISTS schedule_event_subscriptions (
    job_id TEXT NOT NULL REFERENCES scheduled_jobs(id) ON DELETE CASCADE,
    event_name TEXT NOT NULL,
    PRIMARY KEY (job_id, event_name)
);
CREATE INDEX IF NOT EXISTS idx_schedule_event_subscriptions_lookup
    ON schedule_event_subscriptions(event_name, job_id);
