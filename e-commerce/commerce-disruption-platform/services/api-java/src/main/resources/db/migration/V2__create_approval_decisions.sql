-- Author: Animesh Kumar Dubey
CREATE TABLE approval_decision (
    id VARCHAR(100) PRIMARY KEY,
    case_id VARCHAR(80) NOT NULL REFERENCES disruption_case(id),
    tenant_id VARCHAR(100) NOT NULL,
    maker_subject VARCHAR(200) NOT NULL,
    checker_subject VARCHAR(200) NOT NULL,
    decision VARCHAR(16) NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED')),
    reason VARCHAR(1000) NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT uq_approval_case_tenant UNIQUE (case_id, tenant_id),
    CONSTRAINT ck_approval_distinct_subject CHECK (maker_subject <> checker_subject)
);
