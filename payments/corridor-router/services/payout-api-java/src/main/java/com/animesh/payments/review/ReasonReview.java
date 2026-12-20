// Author: Animesh Kumar Dubey
package com.animesh.payments.review;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Instant;
import java.util.UUID;

/** A failure reason the model was unsure about, waiting for an operator to confirm or correct. */
@Entity
@Table(name = "reason_review")
public class ReasonReview {
    public static final String OPEN = "OPEN";
    public static final String RESOLVED = "RESOLVED";

    @Id
    private UUID id;
    @Column(name = "attempt_id")
    private UUID attemptId;
    @Column(name = "payout_id")
    private UUID payoutId;
    @Column(name = "route_id")
    private String routeId;
    @Column(name = "reason_text")
    private String reasonText;
    @Column(name = "suggested_code")
    private String suggestedCode;
    private BigDecimal confidence;
    private String source;
    private String status;
    @Column(name = "resolved_code")
    private String resolvedCode;
    @Column(name = "resolved_by")
    private String resolvedBy;
    @Column(name = "created_at")
    private Instant createdAt;
    @Column(name = "resolved_at")
    private Instant resolvedAt;

    protected ReasonReview() {
    }

    public ReasonReview(UUID attemptId, UUID payoutId, String routeId, String reasonText, String suggestedCode,
            double confidence, String source, Instant now) {
        this.id = UUID.randomUUID();
        this.attemptId = attemptId;
        this.payoutId = payoutId;
        this.routeId = routeId;
        this.reasonText = reasonText.length() > 500 ? reasonText.substring(0, 500) : reasonText;
        this.suggestedCode = suggestedCode;
        this.confidence = BigDecimal.valueOf(confidence).setScale(4, RoundingMode.HALF_UP);
        this.source = source;
        this.status = OPEN;
        this.createdAt = now;
    }

    void resolve(String code, String operator, Instant now) {
        this.resolvedCode = code;
        this.resolvedBy = operator;
        this.status = RESOLVED;
        this.resolvedAt = now;
    }

    public UUID getId() {
        return id;
    }

    public UUID getAttemptId() {
        return attemptId;
    }

    public UUID getPayoutId() {
        return payoutId;
    }

    public String getRouteId() {
        return routeId;
    }

    public String getReasonText() {
        return reasonText;
    }

    public String getSuggestedCode() {
        return suggestedCode;
    }

    public BigDecimal getConfidence() {
        return confidence;
    }

    public String getSource() {
        return source;
    }

    public String getStatus() {
        return status;
    }

    public String getResolvedCode() {
        return resolvedCode;
    }

    public String getResolvedBy() {
        return resolvedBy;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }
}
