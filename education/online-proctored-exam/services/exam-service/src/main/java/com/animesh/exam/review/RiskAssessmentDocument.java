// Author: Animesh Kumar Dubey
package com.animesh.exam.review;

import java.time.Instant;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.Indexed;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

/** The highest-scoring signal of an attempt so far, which is the one a reviewer should look at. */
@Document("risk_assessments")
public class RiskAssessmentDocument {
    @Id private String attemptId;
    @Field("tenant_id") private String tenantId;
    private RiskSignal signal;
    @Indexed(name = "delete_after_ttl", expireAfter = "0s")
    @Field("delete_after") private Instant deleteAfter;

    protected RiskAssessmentDocument() { }

    RiskAssessmentDocument(String tenantId, RiskSignal signal, Instant deleteAfter) {
        this.attemptId = signal.attemptId();
        this.tenantId = tenantId;
        this.signal = signal;
        this.deleteAfter = deleteAfter;
    }

    public String getTenantId() { return tenantId; }
    public RiskSignal getSignal() { return signal; }
    public Instant getDeleteAfter() { return deleteAfter; }
}
