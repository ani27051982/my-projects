// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Version;
import java.time.Instant;

/** Tenant-owned case. It goes from OPEN to DECIDED when an approver decides, and to CLOSED with its outcome. */
@Entity
@Table(name = "disruption_case")
public class DisruptionCase {
    public enum Status { OPEN, DECIDED, CLOSED }

    @Id private String id;
    @Column(nullable = false, length = 100) private String tenantId;
    @Column(nullable = false, length = 80) private String disruptionType;
    @Column(nullable = false, length = 4000) private String summary;
    @Column(nullable = false, length = 200) private String createdBy;
    @Enumerated(EnumType.STRING)
    @Column(nullable = false, length = 32) private Status status;
    @Column(nullable = false) private Instant createdAt;
    @Column(length = 100) private String idempotencyKey;
    @Column(length = 120) private String correlationKey;
    @Version private Long version;

    protected DisruptionCase() { }

    public DisruptionCase(String id, String tenantId, String disruptionType, String summary, String createdBy,
                          String idempotencyKey, String correlationKey, Instant now) {
        this.id = id;
        this.tenantId = tenantId;
        this.disruptionType = disruptionType;
        this.summary = summary;
        this.createdBy = createdBy;
        this.idempotencyKey = idempotencyKey;
        this.correlationKey = correlationKey;
        this.status = Status.OPEN;
        this.createdAt = now;
    }

    void decided() {
        status = Status.DECIDED;
    }

    void closed() {
        status = Status.CLOSED;
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getDisruptionType() { return disruptionType; }
    public String getSummary() { return summary; }
    public String getCreatedBy() { return createdBy; }
    public Status getStatus() { return status; }
    public Instant getCreatedAt() { return createdAt; }
}
