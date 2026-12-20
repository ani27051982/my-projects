-- Author: Animesh Kumar Dubey
-- Audit trail of knowledge documents uploaded through the API.
CREATE TABLE knowledge_document (
    id VARCHAR(100) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    source_id VARCHAR(200) NOT NULL,
    title VARCHAR(200) NOT NULL,
    category VARCHAR(80) NOT NULL,
    chunk_id VARCHAR(64) NOT NULL,
    uploaded_by VARCHAR(200) NOT NULL,
    uploaded_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX idx_knowledge_document_tenant ON knowledge_document (tenant_id, uploaded_at DESC);
