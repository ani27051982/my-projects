// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.UniqueConstraint;
import java.math.BigDecimal;
import java.time.Instant;

/** Append-only approval decision; the approver must be distinct from the case creator. */
@Entity
@Table(name = "approval_decision", uniqueConstraints =
        @UniqueConstraint(name = "uq_approval_case_tenant", columnNames = {"case_id", "tenant_id"}))
public class ApprovalDecision {
    @Id private String id;
    @Column(nullable = false) private String caseId;
    @Column(nullable = false) private String tenantId;
    @Column(nullable = false) private String makerSubject;
    @Column(nullable = false) private String checkerSubject;
    @Column(nullable = false, length = 16) private String decision;
    @Column(nullable = false, length = 1000) private String reason;
    @Column(nullable = false) private Instant decidedAt;
    @Column(length = 32) private String actionType;
    @Column(precision = 14, scale = 2) private BigDecimal estimatedCost;
    @Column(length = 40) private String policyVersion;

    protected ApprovalDecision() { }

    public ApprovalDecision(String id, String caseId, String tenantId, String makerSubject,
                            String checkerSubject, String decision, String reason) {
        this(id, caseId, tenantId, makerSubject, checkerSubject, decision, reason, null, null, null);
    }

    public ApprovalDecision(String id, String caseId, String tenantId, String makerSubject,
                            String checkerSubject, String decision, String reason, String actionType,
                            BigDecimal estimatedCost, String policyVersion) {
        this.actionType = actionType;
        this.estimatedCost = estimatedCost;
        this.policyVersion = policyVersion;
        this.id = id;
        this.caseId = caseId;
        this.tenantId = tenantId;
        this.makerSubject = makerSubject;
        this.checkerSubject = checkerSubject;
        this.decision = decision;
        this.reason = reason;
        this.decidedAt = Instant.now();
    }

    public String getId() { return id; }
    public String getCaseId() { return caseId; }
    public String getTenantId() { return tenantId; }
    public String getMakerSubject() { return makerSubject; }
    public String getCheckerSubject() { return checkerSubject; }
    public String getDecision() { return decision; }
    public String getReason() { return reason; }
    public Instant getDecidedAt() { return decidedAt; }
    public String getActionType() { return actionType; }
    public BigDecimal getEstimatedCost() { return estimatedCost; }
    public String getPolicyVersion() { return policyVersion; }
}
