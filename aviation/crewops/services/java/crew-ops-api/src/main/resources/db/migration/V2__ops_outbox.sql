-- Author: Animesh Kumar Dubey
-- Transactional outbox of crew-ops-api: recovery.requested.v1 and rules.changed.v1 rows are written in the
-- same transaction as the scenario or approval they belong to, and OpsOutboxRelay publishes them to Kafka.
CREATE TABLE ops.outbox_event (
  id         BIGSERIAL PRIMARY KEY,
  topic      TEXT NOT NULL,
  msg_key    TEXT NOT NULL,
  payload    TEXT NOT NULL,   -- kept byte-for-byte as EventJson wrote it
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  sent_at    TIMESTAMPTZ
);
CREATE INDEX outbox_unsent ON ops.outbox_event (id) WHERE sent_at IS NULL;
