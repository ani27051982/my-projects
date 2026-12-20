// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Duration;
import java.time.Instant;
import java.util.UUID;

/** One status event waiting to be delivered, or already delivered, to a merchant's callback URL. */
@Entity
@Table(name = "webhook_delivery")
public class WebhookDelivery {
    public static final String PENDING = "PENDING";
    public static final String DELIVERED = "DELIVERED";
    public static final String FAILED = "FAILED";

    @Id
    private UUID id;
    @Column(name = "payout_id")
    private UUID payoutId;
    @Column(name = "merchant_id")
    private String merchantId;
    private String url;
    @Column(name = "event_type")
    private String eventType;
    private String payload;
    private String status;
    private int attempts;
    @Column(name = "next_attempt_at")
    private Instant nextAttemptAt;
    @Column(name = "last_error")
    private String lastError;
    @Column(name = "created_at")
    private Instant createdAt;
    @Column(name = "delivered_at")
    private Instant deliveredAt;

    protected WebhookDelivery() {
    }

    public WebhookDelivery(UUID payoutId, String merchantId, String url, String eventType, String payload,
            Instant now) {
        this.id = UUID.randomUUID();
        this.payoutId = payoutId;
        this.merchantId = merchantId;
        this.url = url;
        this.eventType = eventType;
        this.payload = payload;
        this.status = PENDING;
        this.nextAttemptAt = now;
        this.createdAt = now;
    }

    void delivered(Instant now) {
        this.attempts++;
        this.status = DELIVERED;
        this.deliveredAt = now;
        this.lastError = null;
    }

    /** Exponential backoff: initial, 2x, 4x ... until maxAttempts, then FAILED. */
    void failed(String error, Instant now, Duration initialBackoff, int maxAttempts) {
        this.attempts++;
        this.lastError = error.length() > 500 ? error.substring(0, 500) : error;
        if (attempts >= maxAttempts) {
            this.status = FAILED;
        } else {
            this.nextAttemptAt = now.plus(initialBackoff.multipliedBy(1L << (attempts - 1)));
        }
    }

    public UUID getId() {
        return id;
    }

    public UUID getPayoutId() {
        return payoutId;
    }

    public String getMerchantId() {
        return merchantId;
    }

    public String getUrl() {
        return url;
    }

    public String getEventType() {
        return eventType;
    }

    public String getPayload() {
        return payload;
    }

    public String getStatus() {
        return status;
    }

    public int getAttempts() {
        return attempts;
    }

    public Instant getNextAttemptAt() {
        return nextAttemptAt;
    }

    public String getLastError() {
        return lastError;
    }
}
