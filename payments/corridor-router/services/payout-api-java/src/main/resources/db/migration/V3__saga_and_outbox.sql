-- Author: Animesh Kumar Dubey
-- The payout saga, one outbox for Kafka and webhooks, and payouts held for an operator.
ALTER TABLE payout ADD COLUMN version BIGINT NOT NULL DEFAULT 0;
CREATE INDEX payout_open ON payout (updated_at) WHERE status IN ('PROCESSING', 'CHECKING', 'HELD');

-- The message id a partner knows the attempt by. Attempts made before this version were sent under
-- an id with 8 characters of the payout id, which is kept for them.
ALTER TABLE attempt ADD COLUMN message_id VARCHAR(35);
UPDATE attempt SET message_id = 'MSG-' || left(payout_id::text, 8) || '-' || attempt_no;
ALTER TABLE attempt ALTER COLUMN message_id SET NOT NULL;
ALTER TABLE attempt ADD COLUMN status_checks INT NOT NULL DEFAULT 0;
ALTER TABLE attempt ADD COLUMN updated_at TIMESTAMPTZ;
UPDATE attempt SET updated_at = created_at;
ALTER TABLE attempt ALTER COLUMN updated_at SET NOT NULL;
ALTER TABLE attempt ADD CONSTRAINT attempt_once UNIQUE (payout_id, attempt_no);
CREATE UNIQUE INDEX attempt_message ON attempt (message_id) WHERE message_id NOT LIKE 'MSG-%';
ALTER TABLE route_decision ADD CONSTRAINT decision_once UNIQUE (payout_id, attempt_no);
-- What the policy saw when it decided (partner health and forecast spread), for training.
ALTER TABLE route_decision ADD COLUMN inputs TEXT NOT NULL DEFAULT '{}';

CREATE TABLE held_resolution (
    payout_id         UUID PRIMARY KEY REFERENCES payout (id),
    outcome           VARCHAR(16)  NOT NULL CHECK (outcome IN ('SETTLED', 'NOT_SENT')),
    reason            VARCHAR(500) NOT NULL,
    partner_reference VARCHAR(64),
    resolved_by       VARCHAR(128) NOT NULL,
    resolved_at       TIMESTAMPTZ  NOT NULL
);

CREATE TABLE outbox_event (
    id              UUID PRIMARY KEY,
    aggregate_id    UUID          NOT NULL,
    merchant_id     VARCHAR(64)   NOT NULL,
    channel         VARCHAR(16)   NOT NULL CHECK (channel IN ('KAFKA', 'WEBHOOK')),
    destination     VARCHAR(500)  NOT NULL,
    event_key       VARCHAR(64)   NOT NULL,
    event_type      VARCHAR(64)   NOT NULL,
    payload         TEXT          NOT NULL,
    status          VARCHAR(16)   NOT NULL,
    attempts        INT           NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ   NOT NULL,
    claimed_until   TIMESTAMPTZ,
    last_error      VARCHAR(500),
    created_at      TIMESTAMPTZ   NOT NULL,
    sent_at         TIMESTAMPTZ
);
CREATE INDEX outbox_due ON outbox_event (next_attempt_at) WHERE status = 'PENDING';
CREATE INDEX outbox_payout ON outbox_event (aggregate_id, created_at);

-- Deliveries that were still waiting move to the outbox. The old table stays for reading.
INSERT INTO outbox_event (id, aggregate_id, merchant_id, channel, destination, event_key, event_type,
                          payload, status, attempts, next_attempt_at, last_error, created_at)
SELECT id, payout_id, merchant_id, 'WEBHOOK', url, payout_id::text, event_type,
       payload, 'PENDING', attempts, next_attempt_at, last_error, created_at
FROM webhook_delivery WHERE status = 'PENDING';
UPDATE webhook_delivery SET status = 'MOVED' WHERE status = 'PENDING';
