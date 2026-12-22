// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import java.time.Instant;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.index.Indexed;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

@Document("proctor_windows")
@CompoundIndex(name = "uniq_attempt_sequence", def = "{'attempt_id': 1, 'sequence': 1}", unique = true)
public class ProctorWindowDocument {
    @Id private String id;
    @Field("tenant_id") private String tenantId;
    @Field("attempt_id") private String attemptId;
    private int sequence;
    @Field("started_at") private Instant startedAt;
    private Measurements measurements;
    /** MongoDB deletes the document at this time. A missing value keeps it, which an open case does. */
    @Indexed(name = "delete_after_ttl", expireAfter = "0s")
    @Field("delete_after") private Instant deleteAfter;

    protected ProctorWindowDocument() { }

    ProctorWindowDocument(ProctorSessionDocument session, int sequence, Instant startedAt, Measurements measurements) {
        this.id = idFor(session.getAttemptId(), sequence);
        this.tenantId = session.getTenantId();
        this.attemptId = session.getAttemptId();
        this.sequence = sequence;
        this.startedAt = startedAt;
        this.measurements = measurements;
        this.deleteAfter = session.getDeleteAfter();
    }

    static String idFor(String attemptId, int sequence) { return attemptId + "/" + sequence; }

    public int getSequence() { return sequence; }
    public Instant getStartedAt() { return startedAt; }
    public Measurements getMeasurements() { return measurements; }
    public Instant getDeleteAfter() { return deleteAfter; }
}
