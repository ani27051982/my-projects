-- Author: Animesh Kumar Dubey
-- Each channel of the outbox is read by itself, so a queue of Kafka events is not in a webhook's way.
CREATE INDEX outbox_due_by_channel ON outbox_event (channel, next_attempt_at) WHERE status = 'PENDING';
DROP INDEX outbox_due;
