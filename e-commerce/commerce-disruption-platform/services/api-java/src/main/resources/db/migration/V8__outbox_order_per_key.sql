-- Author: Animesh Kumar Dubey
-- The relay asks for every waiting message whether an older one with the same topic and key waits too.
CREATE INDEX idx_outbox_key ON outbox_event (topic, event_key, created_at, id) WHERE status = 'PENDING';
