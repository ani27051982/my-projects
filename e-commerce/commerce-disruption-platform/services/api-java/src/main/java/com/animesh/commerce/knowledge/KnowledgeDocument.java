// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Instant;

/** Audit record of a knowledge document a tenant uploaded for the agents to cite. */
@Entity
@Table(name = "knowledge_document")
public class KnowledgeDocument {
    @Id private String id;
    @Column(nullable = false) private String tenantId;
    @Column(nullable = false) private String sourceId;
    @Column(nullable = false) private String title;
    @Column(nullable = false) private String category;
    @Column(nullable = false) private String chunkId;
    @Column(nullable = false) private String uploadedBy;
    @Column(nullable = false) private Instant uploadedAt;

    protected KnowledgeDocument() { }

    public KnowledgeDocument(String id, String tenantId, String sourceId, String title, String category,
                             String chunkId, String uploadedBy) {
        this.id = id;
        this.tenantId = tenantId;
        this.sourceId = sourceId;
        this.title = title;
        this.category = category;
        this.chunkId = chunkId;
        this.uploadedBy = uploadedBy;
        this.uploadedAt = Instant.now();
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getSourceId() { return sourceId; }
    public String getTitle() { return title; }
    public String getCategory() { return category; }
    public String getChunkId() { return chunkId; }
    public String getUploadedBy() { return uploadedBy; }
    public Instant getUploadedAt() { return uploadedAt; }
}
