// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.math.BigDecimal;
import java.time.Instant;

/** Append-only decision; the approver is never the case creator. It names the investigation they saw. */
@Entity
@Table(name = "approval_decision")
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
    @Column(length = 80) private String investigationId;

    protected ApprovalDecision() { }

    public ApprovalDecision(String id, DisruptionCase item, String checkerSubject, String decision, String reason,
                            String actionType, BigDecimal estimatedCost, String policyVersion, String investigationId,
                            Instant now) {
        this.id = id;
        this.caseId = item.getId();
        this.tenantId = item.getTenantId();
        this.makerSubject = item.getCreatedBy();
        this.checkerSubject = checkerSubject;
        this.decision = decision;
        this.reason = reason;
        this.actionType = actionType;
        this.estimatedCost = estimatedCost;
        this.policyVersion = policyVersion;
        this.investigationId = investigationId;
        this.decidedAt = now;
    }

    public String getId() { return id; }
    public String getCaseId() { return caseId; }
    public String getCheckerSubject() { return checkerSubject; }
    public String getDecision() { return decision; }
    public String getReason() { return reason; }
    public Instant getDecidedAt() { return decidedAt; }
    public String getActionType() { return actionType; }
    public BigDecimal getEstimatedCost() { return estimatedCost; }
    public String getPolicyVersion() { return policyVersion; }
    public String getInvestigationId() { return investigationId; }
}
