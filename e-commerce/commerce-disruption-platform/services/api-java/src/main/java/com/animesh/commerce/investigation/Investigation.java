// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Version;
import java.time.Instant;

/** One run of the agents for a case: what was asked, how far it is, and the result the approver sees. */
@Entity
@Table(name = "investigation")
public class Investigation {
    /** INSUFFICIENT means that the agents finished but found too little evidence to recommend anything. */
    public enum Status {
        QUEUED, RUNNING, DONE, INSUFFICIENT, FAILED;

        public boolean open() {
            return this == QUEUED || this == RUNNING;
        }
    }

    @Id private String id;
    private String caseId;
    private String tenantId;
    @Enumerated(EnumType.STRING) private Status status;
    private String request;
    private String result;
    private String errorCode;
    private int modelCalls;
    private String requestedBy;
    private Instant createdAt;
    private Instant expiresAt;
    private Instant finishedAt;
    @Version private long version;

    protected Investigation() { }

    public Investigation(String id, String caseId, String tenantId, String request, String requestedBy, Instant now,
                         Instant expiresAt) {
        this.id = id;
        this.caseId = caseId;
        this.tenantId = tenantId;
        this.status = Status.QUEUED;
        this.request = request;
        this.requestedBy = requestedBy;
        this.createdAt = now;
        this.expiresAt = expiresAt;
    }

    void running() {
        status = Status.RUNNING;
    }

    void finished(Status outcome, String analysis, int calls, Instant now) {
        status = outcome;
        result = analysis;
        errorCode = null; // It can have timed out before.
        modelCalls = calls;
        finishedAt = now;
    }

    void failed(String code, int calls, Instant now) {
        status = Status.FAILED;
        errorCode = code;
        modelCalls = calls;
        finishedAt = now;
    }

    public String getId() { return id; }
    public String getCaseId() { return caseId; }
    public String getTenantId() { return tenantId; }
    public Status getStatus() { return status; }
    public String getRequest() { return request; }
    public String getResult() { return result; }
    public String getErrorCode() { return errorCode; }
    public int getModelCalls() { return modelCalls; }
    public String getRequestedBy() { return requestedBy; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getExpiresAt() { return expiresAt; }
    public Instant getFinishedAt() { return finishedAt; }
}
