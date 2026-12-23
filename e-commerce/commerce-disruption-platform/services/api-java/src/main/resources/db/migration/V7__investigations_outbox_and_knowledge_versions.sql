-- Author: Animesh Kumar Dubey
-- Investigations as stored background jobs, one outbox for Kafka, versioned knowledge documents,
-- and what really happened after a decision, so that models can learn from it.
CREATE TABLE investigation (
    id           VARCHAR(80) PRIMARY KEY,
    case_id      VARCHAR(80)  NOT NULL REFERENCES disruption_case (id),
    tenant_id    VARCHAR(100) NOT NULL,
    status       VARCHAR(16)  NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'DONE', 'INSUFFICIENT', 'FAILED')),
    request      TEXT         NOT NULL,
    result       TEXT,
    error_code   VARCHAR(80),
    model_calls  INT          NOT NULL DEFAULT 0,
    requested_by VARCHAR(200) NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL,
    expires_at   TIMESTAMPTZ  NOT NULL,
    finished_at  TIMESTAMPTZ,
    version      BIGINT       NOT NULL DEFAULT 0
);
CREATE INDEX idx_investigation_case ON investigation (tenant_id, case_id, created_at DESC);
-- One investigation at a time per case, also when two requests arrive together.
CREATE UNIQUE INDEX uq_investigation_open ON investigation (case_id) WHERE status IN ('QUEUED', 'RUNNING');
CREATE INDEX idx_investigation_expiry ON investigation (expires_at) WHERE status IN ('QUEUED', 'RUNNING');

CREATE TABLE investigation_step (
    investigation_id VARCHAR(80)   NOT NULL REFERENCES investigation (id),
    seq              INT           NOT NULL,
    agent            VARCHAR(40)   NOT NULL,
    kind             VARCHAR(20)   NOT NULL,
    text             VARCHAR(2000) NOT NULL,
    created_at       TIMESTAMPTZ   NOT NULL,
    PRIMARY KEY (investigation_id, seq)
);

CREATE TABLE outbox_event (
    id              UUID PRIMARY KEY,
    aggregate_id    VARCHAR(100)  NOT NULL,
    topic           VARCHAR(200)  NOT NULL,
    event_key       VARCHAR(200)  NOT NULL,
    payload         TEXT          NOT NULL,
    trace_parent    VARCHAR(60),
    status          VARCHAR(16)   NOT NULL,
    attempts        INT           NOT NULL DEFAULT 0,
    next_attempt_at TIMESTAMPTZ   NOT NULL,
    claimed_until   TIMESTAMPTZ,
    last_error      VARCHAR(500),
    created_at      TIMESTAMPTZ   NOT NULL,
    sent_at         TIMESTAMPTZ
);
CREATE INDEX idx_outbox_due ON outbox_event (next_attempt_at) WHERE status = 'PENDING';

-- Knowledge documents get versions. Documents from before this version are in use as they are; their
-- text was never stored here, only in the search index.
ALTER TABLE knowledge_document ALTER COLUMN chunk_id DROP NOT NULL;
ALTER TABLE knowledge_document ADD COLUMN body TEXT;
ALTER TABLE knowledge_document ADD COLUMN version INT;
ALTER TABLE knowledge_document ADD COLUMN status VARCHAR(16);
ALTER TABLE knowledge_document ADD COLUMN attempts INT NOT NULL DEFAULT 0;
ALTER TABLE knowledge_document ADD COLUMN next_attempt_at TIMESTAMPTZ;
ALTER TABLE knowledge_document ADD COLUMN claimed_until TIMESTAMPTZ;
ALTER TABLE knowledge_document ADD COLUMN last_error VARCHAR(500);
UPDATE knowledge_document d SET version = v.version, status = CASE WHEN v.newest THEN 'ACTIVE' ELSE 'REPLACED' END
FROM (SELECT id, row_number() OVER (PARTITION BY tenant_id, source_id ORDER BY uploaded_at, id) AS version,
             row_number() OVER (PARTITION BY tenant_id, source_id ORDER BY uploaded_at DESC, id DESC) = 1 AS newest
      FROM knowledge_document) v WHERE v.id = d.id;
ALTER TABLE knowledge_document ALTER COLUMN version SET NOT NULL;
ALTER TABLE knowledge_document ALTER COLUMN status SET NOT NULL;
ALTER TABLE knowledge_document ADD CONSTRAINT ck_knowledge_status
    CHECK (status IN ('PENDING', 'INDEXED', 'ACTIVE', 'REPLACED', 'FAILED'));
CREATE UNIQUE INDEX uq_knowledge_version ON knowledge_document (tenant_id, source_id, version);
CREATE INDEX idx_knowledge_due ON knowledge_document (next_attempt_at) WHERE status IN ('PENDING', 'INDEXED');

-- A decided case is no longer open, and a closed one has a known outcome.
UPDATE disruption_case c SET status = 'DECIDED'
WHERE EXISTS (SELECT 1 FROM approval_decision a WHERE a.case_id = c.id);
ALTER TABLE disruption_case ADD COLUMN version BIGINT NOT NULL DEFAULT 0;
ALTER TABLE disruption_case ADD CONSTRAINT ck_case_status CHECK (status IN ('OPEN', 'DECIDED', 'CLOSED'));
ALTER TABLE approval_decision ADD COLUMN investigation_id VARCHAR(80) REFERENCES investigation (id);

CREATE TABLE case_outcome (
    case_id        VARCHAR(80) PRIMARY KEY REFERENCES disruption_case (id),
    tenant_id      VARCHAR(100) NOT NULL,
    stockout_hours DOUBLE PRECISION CHECK (stockout_hours >= 0),
    delay_hours    DOUBLE PRECISION NOT NULL CHECK (delay_hours >= 0),
    notes          VARCHAR(1000),
    recorded_by    VARCHAR(200) NOT NULL,
    recorded_at    TIMESTAMPTZ  NOT NULL
);

-- What the models learn from: one row per decided investigation, with the outcome once it is known.
CREATE VIEW training_example AS
SELECT i.id AS investigation_id, i.tenant_id, c.disruption_type, i.request, i.result, i.finished_at,
       a.decision, a.action_type, a.estimated_cost, a.decided_at,
       o.stockout_hours, o.delay_hours, o.recorded_at
FROM approval_decision a
JOIN investigation i ON i.id = a.investigation_id AND i.status = 'DONE'
JOIN disruption_case c ON c.id = a.case_id
LEFT JOIN case_outcome o ON o.case_id = a.case_id;
