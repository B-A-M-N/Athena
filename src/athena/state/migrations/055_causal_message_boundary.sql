ALTER TABLE messages ADD COLUMN session_ordinal INTEGER;
ALTER TABLE events ADD COLUMN session_message_watermark INTEGER NOT NULL DEFAULT 0;

CREATE INDEX idx_messages_session_ordinal
    ON messages(session_id, session_ordinal);
CREATE INDEX idx_events_session_message_boundary
    ON events(session_id, session_message_watermark);
