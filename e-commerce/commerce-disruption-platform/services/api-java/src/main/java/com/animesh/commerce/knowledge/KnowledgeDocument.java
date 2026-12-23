// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Duration;
import java.time.Instant;

/** One version of a knowledge document, and how far it has come on its way into the search index. */
@Entity
@Table(name = "knowledge_document")
public class KnowledgeDocument {
    /** PENDING, INDEXED, ACTIVE, then REPLACED by a newer version. FAILED versions were never used. */
    public enum Status { PENDING, INDEXED, ACTIVE, REPLACED, FAILED }

    @Id private String id;
    @Column(nullable = false) private String tenantId;
    @Column(nullable = false) private String sourceId;
    @Column(nullable = false) private int version;
    @Column(nullable = false) private String title;
    @Column(nullable = false) private String category;
    private String body;
    private String chunkId;
    @Enumerated(EnumType.STRING)
    @Column(nullable = false) private Status status;
    private int attempts;
    private Instant nextAttemptAt;
    private Instant claimedUntil;
    private String lastError;
    @Column(nullable = false) private String uploadedBy;
    @Column(nullable = false) private Instant uploadedAt;

    protected KnowledgeDocument() { }

    public KnowledgeDocument(String id, String tenantId, String sourceId, int version, String title, String category,
                             String body, String uploadedBy, Instant now) {
        this.id = id;
        this.tenantId = tenantId;
        this.sourceId = sourceId;
        this.version = version;
        this.title = title;
        this.category = category;
        this.body = body;
        this.uploadedBy = uploadedBy;
        this.uploadedAt = now;
        this.status = Status.PENDING;
        this.nextAttemptAt = now;
    }

    void indexed(String chunk) {
        chunkId = chunk;
        status = Status.INDEXED;
    }

    void activated() {
        status = Status.ACTIVE;
        done(null);
    }

    void failedTry(String error, Instant now, Duration firstWait) {
        attempts++;
        lastError = error;
        claimedUntil = null;
        nextAttemptAt = now.plus(firstWait.multipliedBy(1L << (attempts - 1)));
    }

    void failed(String error) {
        status = Status.FAILED;
        done(error);
    }

    private void done(String error) {
        lastError = error;
        claimedUntil = null;
        nextAttemptAt = null;
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getSourceId() { return sourceId; }
    public int getVersion() { return version; }
    public String getTitle() { return title; }
    public String getCategory() { return category; }
    public String getBody() { return body; }
    public String getChunkId() { return chunkId; }
    public Status getStatus() { return status; }
    public int getAttempts() { return attempts; }
    public Instant getNextAttemptAt() { return nextAttemptAt; }
    public String getLastError() { return lastError; }
    public String getUploadedBy() { return uploadedBy; }
    public Instant getUploadedAt() { return uploadedAt; }
}
