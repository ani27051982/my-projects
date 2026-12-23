// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Transient;
import java.time.Instant;
import java.util.UUID;
import org.springframework.data.domain.Persistable;

/** What an operator found out about a held payout, why they are sure, and who they are. */
@Entity
@Table(name = "held_resolution")
public class HeldResolution implements Persistable<UUID> {
    public static final String SETTLED = "SETTLED";
    public static final String NOT_SENT = "NOT_SENT";

    @Id
    @Column(name = "payout_id")
    private UUID payoutId;
    private String outcome;
    private String reason;
    @Column(name = "partner_reference")
    private String partnerReference;
    @Column(name = "resolved_by")
    private String resolvedBy;
    @Column(name = "resolved_at")
    private Instant resolvedAt;
    @Transient
    private boolean fresh;

    protected HeldResolution() {
    }

    public HeldResolution(UUID payoutId, String outcome, String reason, String partnerReference,
            String resolvedBy, Instant now) {
        this.payoutId = payoutId;
        this.outcome = outcome;
        this.reason = reason;
        this.partnerReference = partnerReference;
        this.resolvedBy = resolvedBy;
        this.resolvedAt = now;
        this.fresh = true;
    }

    @Override
    public UUID getId() {
        return payoutId;
    }

    /** Always inserted, never merged, so two operators cannot overwrite each other. */
    @Override
    public boolean isNew() {
        return fresh;
    }

    public String getOutcome() {
        return outcome;
    }

    public String getReason() {
        return reason;
    }

    public String getPartnerReference() {
        return partnerReference;
    }

    public String getResolvedBy() {
        return resolvedBy;
    }

    public Instant getResolvedAt() {
        return resolvedAt;
    }
}
