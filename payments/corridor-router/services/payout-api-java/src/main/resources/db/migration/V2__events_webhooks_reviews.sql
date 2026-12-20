-- Author: Animesh Kumar Dubey
-- Status webhooks (an outbox that a scheduler delivers) and the review queue for reason codes.
ALTER TABLE payout ADD COLUMN callback_url VARCHAR(500);

CREATE TABLE webhook_delivery (
    id              UUID PRIMARY KEY,
    payout_id       UUID          NOT NULL REFERENCES payout (id),
    merchant_id     VARCHAR(64)   NOT NULL,
    url             VARCHAR(500)  NOT NULL,
    event_type      VARCHAR(64)   NOT NULL,
    payload         TEXT          NOT NULL,
    status          VARCHAR(16)   NOT NULL,
    attempts        INT           NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ   NOT NULL,
    last_error      VARCHAR(500),
    created_at      TIMESTAMPTZ   NOT NULL,
    delivered_at    TIMESTAMPTZ
);
CREATE INDEX webhook_delivery_due ON webhook_delivery (status, next_attempt_at);

CREATE TABLE reason_review (
    id             UUID PRIMARY KEY,
    attempt_id     UUID          NOT NULL REFERENCES attempt (id),
    payout_id      UUID          NOT NULL REFERENCES payout (id),
    route_id       VARCHAR(64)   NOT NULL,
    reason_text    VARCHAR(500)  NOT NULL,
    suggested_code VARCHAR(8)    NOT NULL,
    confidence     NUMERIC(5, 4) NOT NULL,
    source         VARCHAR(16)   NOT NULL,
    status         VARCHAR(16)   NOT NULL,
    resolved_code  VARCHAR(8),
    resolved_by    VARCHAR(128),
    created_at     TIMESTAMPTZ   NOT NULL,
    resolved_at    TIMESTAMPTZ
);
CREATE INDEX reason_review_status ON reason_review (status, created_at);
