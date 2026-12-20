// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import com.animesh.payments.partner.PartnerResult;
import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.UUID;

/** What happened when one route was tried. */
@Entity
@Table(name = "attempt")
public class Attempt {
    @Id
    private UUID id;
    @Column(name = "payout_id")
    private UUID payoutId;
    @Column(name = "decision_id")
    private UUID decisionId;
    @Column(name = "attempt_no")
    private int attemptNo;
    @Column(name = "route_id")
    private String routeId;
    @Enumerated(EnumType.STRING)
    private PartnerResult.Status status;
    @Column(name = "partner_reference")
    private String partnerReference;
    @Column(name = "reason_text")
    private String reasonText;
    @Column(name = "iso_reason")
    private String isoReason;
    @Column(name = "latency_ms")
    private long latencyMs;
    @Column(name = "fee_amount")
    private BigDecimal feeAmount;
    @Column(name = "created_at")
    private Instant createdAt;

    protected Attempt() {
    }

    public Attempt(UUID payoutId, UUID decisionId, int attemptNo, String routeId, PartnerResult result,
            String isoReason, BigDecimal feeAmount, Instant now) {
        this.id = UUID.randomUUID();
        this.payoutId = payoutId;
        this.decisionId = decisionId;
        this.attemptNo = attemptNo;
        this.routeId = routeId;
        this.status = result.status();
        this.partnerReference = result.reference();
        this.reasonText = result.reasonText();
        this.isoReason = isoReason;
        this.latencyMs = result.latencyMs();
        this.feeAmount = feeAmount;
        this.createdAt = now;
    }

    public UUID getId() {
        return id;
    }

    public UUID getPayoutId() {
        return payoutId;
    }

    /** An operator's reviewed code replaces the model's suggestion. */
    public void resolveReason(String isoCode) {
        this.isoReason = isoCode;
    }

    public int getAttemptNo() {
        return attemptNo;
    }

    public String getRouteId() {
        return routeId;
    }

    public PartnerResult.Status getStatus() {
        return status;
    }

    public String getPartnerReference() {
        return partnerReference;
    }

    public String getReasonText() {
        return reasonText;
    }

    public String getIsoReason() {
        return isoReason;
    }

    public long getLatencyMs() {
        return latencyMs;
    }

    public BigDecimal getFeeAmount() {
        return feeAmount;
    }
}
