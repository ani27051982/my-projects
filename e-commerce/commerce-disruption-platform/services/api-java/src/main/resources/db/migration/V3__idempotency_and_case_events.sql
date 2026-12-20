-- Author: Animesh Kumar Dubey
-- Idempotent case creation and the case timeline fed by Kafka events.
ALTER TABLE disruption_case ADD COLUMN idempotency_key VARCHAR(100);
ALTER TABLE disruption_case ADD COLUMN correlation_key VARCHAR(120);

CREATE UNIQUE INDEX uq_disruption_case_idempotency
    ON disruption_case (tenant_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE INDEX idx_disruption_case_open_correlation
    ON disruption_case (tenant_id, correlation_key, status);

CREATE TABLE case_event (
    id VARCHAR(100) PRIMARY KEY,
    case_id VARCHAR(80) NOT NULL REFERENCES disruption_case(id),
    tenant_id VARCHAR(100) NOT NULL,
    event_id VARCHAR(120) NOT NULL,
    source VARCHAR(20) NOT NULL,
    event_type VARCHAR(40) NOT NULL,
    entity_id VARCHAR(120) NOT NULL,
    summary VARCHAR(4000) NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_case_event_tenant_event UNIQUE (tenant_id, event_id)
);

CREATE INDEX idx_case_event_case ON case_event (case_id, occurred_at);
