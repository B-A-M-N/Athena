CREATE INDEX IF NOT EXISTS idx_provider_usage_aggregate
    ON provider_usage(provider, model, started_at);
