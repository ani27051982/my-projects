// Author: Animesh Kumar Dubey
package com.animesh.commerce.outbox;

import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Duration;
import java.time.Instant;
import java.util.UUID;

/** One Kafka message that was saved with the data it describes and is waiting to be sent. */
@Entity
@Table(name = "outbox_event")
public class OutboxEvent {
    public enum Status { PENDING, SENT }

    private static final Duration FIRST_WAIT = Duration.ofSeconds(2);
    private static final Duration LONGEST_WAIT = Duration.ofMinutes(5);

    @Id
    private UUID id;
    private String aggregateId;
    private String topic;
    private String eventKey;
    private String payload;
    /** The trace of the request that caused the message, so that its consumer can go on with it. */
    private String traceParent;
    @Enumerated(EnumType.STRING)
    private Status status;
    private int attempts;
    private Instant nextAttemptAt;
    private Instant claimedUntil;
    private String lastError;
    private Instant createdAt;
    private Instant sentAt;

    protected OutboxEvent() {
    }

    public OutboxEvent(String aggregateId, String topic, String eventKey, String payload, String traceParent,
                       Instant now) {
        this.id = UUID.randomUUID();
        this.aggregateId = aggregateId;
        this.topic = topic;
        this.eventKey = eventKey;
        this.payload = payload;
        this.traceParent = traceParent;
        this.status = Status.PENDING;
        this.nextAttemptAt = now;
        this.createdAt = now;
    }

    void sent(Instant now) {
        attempts++;
        status = Status.SENT;
        sentAt = now;
        claimedUntil = null;
        lastError = null;
    }

    /** Waits twice as long after every failure, up to five minutes, and never gives up. */
    void failed(String error, Instant now) {
        attempts++;
        lastError = error.length() > 500 ? error.substring(0, 500) : error;
        claimedUntil = null;
        Duration wait = FIRST_WAIT.multipliedBy(1L << Math.min(attempts - 1, 20));
        nextAttemptAt = now.plus(wait.compareTo(LONGEST_WAIT) > 0 ? LONGEST_WAIT : wait);
    }

    public UUID getId() { return id; }
    public String getTopic() { return topic; }
    public String getEventKey() { return eventKey; }
    public String getTraceParent() { return traceParent; }
    public String getPayload() { return payload; }
    public Status getStatus() { return status; }
    public int getAttempts() { return attempts; }
    public Instant getNextAttemptAt() { return nextAttemptAt; }
    public String getLastError() { return lastError; }
}
