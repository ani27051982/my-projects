// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Duration;
import java.time.Instant;
import java.util.UUID;

/** One message that was saved with the data it describes and is waiting to leave the service. */
@Entity
@Table(name = "outbox_event")
public class OutboxEvent {
    public enum Channel { KAFKA, WEBHOOK }

    public enum Status { PENDING, SENT, FAILED }

    private static final Duration LONGEST_WAIT = Duration.ofMinutes(5);

    @Id
    private UUID id;
    @Column(name = "aggregate_id")
    private UUID aggregateId;
    @Column(name = "merchant_id")
    private String merchantId;
    @Enumerated(EnumType.STRING)
    private Channel channel;
    private String destination;
    @Column(name = "event_key")
    private String eventKey;
    @Column(name = "event_type")
    private String eventType;
    private String payload;
    @Enumerated(EnumType.STRING)
    private Status status;
    private int attempts;
    @Column(name = "next_attempt_at")
    private Instant nextAttemptAt;
    @Column(name = "claimed_until")
    private Instant claimedUntil;
    @Column(name = "last_error")
    private String lastError;
    @Column(name = "created_at")
    private Instant createdAt;
    @Column(name = "sent_at")
    private Instant sentAt;

    protected OutboxEvent() {
    }

    public OutboxEvent(UUID id, UUID aggregateId, String merchantId, Channel channel, String destination,
            String eventKey, String eventType, String payload, Instant now) {
        this.id = id;
        this.aggregateId = aggregateId;
        this.merchantId = merchantId;
        this.channel = channel;
        this.destination = destination;
        this.eventKey = eventKey;
        this.eventType = eventType;
        this.payload = payload;
        this.status = Status.PENDING;
        this.nextAttemptAt = now;
        this.createdAt = now;
    }

    void sent(Instant now) {
        this.attempts++;
        this.status = Status.SENT;
        this.sentAt = now;
        this.claimedUntil = null;
        this.lastError = null;
    }

    /** Waits twice as long after every failure. With {@code maxAttempts} 0 it never gives up. */
    void failed(String error, Instant now, Duration firstWait, int maxAttempts) {
        this.attempts++;
        this.lastError = error.length() > 500 ? error.substring(0, 500) : error;
        this.claimedUntil = null;
        if (maxAttempts > 0 && attempts >= maxAttempts) {
            this.status = Status.FAILED;
            return;
        }
        Duration wait = firstWait.multipliedBy(1L << Math.min(attempts - 1, 20));
        this.nextAttemptAt = now.plus(wait.compareTo(LONGEST_WAIT) > 0 ? LONGEST_WAIT : wait);
    }

    /** Puts the event back without counting a try, because it was never sent. */
    void postponed(String why, Instant until) {
        this.lastError = why;
        this.claimedUntil = null;
        this.nextAttemptAt = until;
    }

    public UUID getId() {
        return id;
    }

    public UUID getAggregateId() {
        return aggregateId;
    }

    public String getMerchantId() {
        return merchantId;
    }

    public Channel getChannel() {
        return channel;
    }

    public String getDestination() {
        return destination;
    }

    public String getEventKey() {
        return eventKey;
    }

    public String getEventType() {
        return eventType;
    }

    public String getPayload() {
        return payload;
    }

    public Status getStatus() {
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
