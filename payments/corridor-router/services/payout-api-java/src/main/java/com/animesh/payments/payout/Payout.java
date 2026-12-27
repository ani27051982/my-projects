// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import jakarta.persistence.Version;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.UUID;

@Entity
@Table(name = "payout")
public class Payout {
    private static final int REASON_LENGTH = 256;

    @Id
    private UUID id;
    @Column(name = "merchant_id")
    private String merchantId;
    @Column(name = "idempotency_key")
    private String idempotencyKey;
    @Column(name = "request_hash")
    private String requestHash;
    private BigDecimal amount;
    @Column(name = "source_currency")
    private String sourceCurrency;
    @Column(name = "target_currency")
    private String targetCurrency;
    private String corridor;
    private String purpose;
    @Column(name = "merchant_tier")
    private String merchantTier;
    @Column(name = "beneficiary_name")
    private String beneficiaryName;
    @Column(name = "beneficiary_account")
    private String beneficiaryAccount;
    @Enumerated(EnumType.STRING)
    private PayoutStatus status;
    @Column(name = "failure_reason")
    private String failureReason;
    @Column(name = "created_at")
    private Instant createdAt;
    @Column(name = "updated_at")
    private Instant updatedAt;
    @Column(name = "callback_url")
    private String callbackUrl;

    @Version
    private long version;

    protected Payout() {
    }

    public Payout(String merchantId, String idempotencyKey, String requestHash, BigDecimal amount,
            String sourceCurrency, String targetCurrency, String purpose, String merchantTier,
            String beneficiaryName, String beneficiaryAccount, Instant now) {
        this.id = UUID.randomUUID();
        this.merchantId = merchantId;
        this.idempotencyKey = idempotencyKey;
        this.requestHash = requestHash;
        this.amount = amount;
        this.sourceCurrency = sourceCurrency;
        this.targetCurrency = targetCurrency;
        this.corridor = sourceCurrency + "-" + targetCurrency;
        this.purpose = purpose;
        this.merchantTier = merchantTier;
        this.beneficiaryName = beneficiaryName;
        this.beneficiaryAccount = beneficiaryAccount;
        this.status = PayoutStatus.PROCESSING;
        this.createdAt = now;
        this.updatedAt = now;
    }

    /** Moves an open payout to another open state, for example from PROCESSING to CHECKING. */
    public void moveTo(PayoutStatus openStatus, String reason, Instant now) {
        this.status = openStatus;
        this.failureReason = reason;
        this.updatedAt = now;
    }

    public void finish(PayoutStatus finalStatus, String reason, Instant now) {
        this.status = finalStatus;
        // The reason can hold a partner's own words, however long they are.
        this.failureReason = reason == null || reason.length() <= REASON_LENGTH ? reason
                : reason.substring(0, REASON_LENGTH);
        this.updatedAt = now;
    }

    public UUID getId() {
        return id;
    }

    public String getCallbackUrl() {
        return callbackUrl;
    }

    public void setCallbackUrl(String callbackUrl) {
        this.callbackUrl = callbackUrl;
    }

    public String getMerchantId() {
        return merchantId;
    }

    public String getRequestHash() {
        return requestHash;
    }

    public BigDecimal getAmount() {
        return amount;
    }

    /** The amount is what the beneficiary receives, so it is in the target currency. */
    public String getAmountCurrency() {
        return targetCurrency;
    }

    public String getSourceCurrency() {
        return sourceCurrency;
    }

    public String getTargetCurrency() {
        return targetCurrency;
    }

    public String getCorridor() {
        return corridor;
    }

    public String getPurpose() {
        return purpose;
    }

    public String getMerchantTier() {
        return merchantTier;
    }

    public String getBeneficiaryName() {
        return beneficiaryName;
    }

    public String getBeneficiaryAccount() {
        return beneficiaryAccount;
    }

    public PayoutStatus getStatus() {
        return status;
    }

    public String getFailureReason() {
        return failureReason;
    }

    public Instant getCreatedAt() {
        return createdAt;
    }

    public Instant getUpdatedAt() {
        return updatedAt;
    }
}
