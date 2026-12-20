-- Author: Animesh Kumar Dubey
CREATE TABLE disruption_case (
    id VARCHAR(80) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    disruption_type VARCHAR(80) NOT NULL,
    summary VARCHAR(4000) NOT NULL,
    created_by VARCHAR(200) NOT NULL,
    status VARCHAR(32) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_disruption_case_tenant_created
    ON disruption_case (tenant_id, created_at DESC);
