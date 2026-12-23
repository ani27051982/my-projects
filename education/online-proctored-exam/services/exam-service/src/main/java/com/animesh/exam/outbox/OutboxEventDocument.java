// Author: Animesh Kumar Dubey
package com.animesh.exam.outbox;

import java.time.Instant;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.index.Indexed;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

@Document("outbox_events")
@CompoundIndex(name = "outbox_due", def = "{'status': 1, 'next_attempt_at': 1}")
public class OutboxEventDocument {
    static final String PENDING = "PENDING";
    static final String PUBLISHING = "PUBLISHING";
    static final String PUBLISHED = "PUBLISHED";
    /** Given up after many tries. Kept for a person to look at and replay. */
    static final String FAILED = "FAILED";

    @Id private String id;
    private String topic;
    @Field("aggregate_id") private String aggregateId;
    @Field("tenant_id") private String tenantId;
    private String payload;
    /** Ties the message to the request it came from, so that a trace goes on in Kafka. */
    @Field("trace_parent") private String traceParent;
    private String status;
    private int attempts;
    @Field("created_at") private Instant createdAt;
    /** When a relay may pick the event up. While one is sending it, this is the end of its lease. */
    @Field("next_attempt_at") private Instant nextAttemptAt;
    @Field("claimed_by") private String claimedBy;
    /** Sent events are deleted a week later. */
    @Indexed(name = "published_ttl", expireAfter = "7d")
    @Field("published_at") private Instant publishedAt;
    @Field("last_error") private String lastError;

    protected OutboxEventDocument() { }

    public OutboxEventDocument(String id, String topic, String aggregateId, String tenantId, String payload,
            String traceParent, Instant now) {
        this.id = id;
        this.topic = topic;
        this.aggregateId = aggregateId;
        this.tenantId = tenantId;
        this.payload = payload;
        this.traceParent = traceParent;
        this.status = PENDING;
        this.createdAt = now;
        this.nextAttemptAt = now;
    }

    public String getId() { return id; }
    public String getTopic() { return topic; }
    public String getAggregateId() { return aggregateId; }
    public String getPayload() { return payload; }
    public String getTraceParent() { return traceParent; }
    public String getStatus() { return status; }
    public int getAttempts() { return attempts; }
}
