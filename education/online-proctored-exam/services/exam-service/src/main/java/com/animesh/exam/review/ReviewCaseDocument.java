// Author: Animesh Kumar Dubey
package com.animesh.exam.review;

import java.time.Instant;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

@Document("review_cases")
@CompoundIndex(name = "uniq_tenant_attempt", def = "{'tenant_id': 1, 'attempt_id': 1}", unique = true)
@CompoundIndex(name = "tenant_review_queue", def = "{'tenant_id': 1, 'status': 1, 'score': -1, 'created_at': 1}")
public class ReviewCaseDocument {
    public static final String FROM_MODEL = "risk_model";
    public static final String BY_HAND = "manual";

    @Id private String id;
    @Field("tenant_id") private String tenantId;
    @Field("attempt_id") private String attemptId;
    private String source;
    private Double score;
    private ReviewStatus status;
    @Field("reviewer_id") private String reviewerId;
    private String outcome;
    private String reason;
    private Appeal appeal;
    @Field("created_at") private Instant createdAt;
    @Field("decided_at") private Instant decidedAt;

    protected ReviewCaseDocument() { }

    public ReviewCaseDocument(String id, String tenantId, String attemptId, String source, Double score, Instant createdAt) {
        this.id = id;
        this.tenantId = tenantId;
        this.attemptId = attemptId;
        this.source = source;
        this.score = score;
        this.status = ReviewStatus.OPEN;
        this.createdAt = createdAt;
    }

    public String getId() { return id; }
    public String getTenantId() { return tenantId; }
    public String getAttemptId() { return attemptId; }
    public String getSource() { return source; }
    public Double getScore() { return score; }
    public ReviewStatus getStatus() { return status; }
    public String getReviewerId() { return reviewerId; }
    public String getOutcome() { return outcome; }
    public String getReason() { return reason; }
    public Appeal getAppeal() { return appeal; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getDecidedAt() { return decidedAt; }

    public record Appeal(String statement, @Field("created_at") Instant createdAt,
            @Field("reviewer_id") String reviewerId, String outcome, String reason,
            @Field("decided_at") Instant decidedAt) {
        static Appeal opened(String statement, Instant now) { return new Appeal(statement, now, null, null, null, null); }

        Appeal decided(String reviewerId, String outcome, String reason, Instant now) {
            return new Appeal(statement, createdAt, reviewerId, outcome, reason, now);
        }
    }
}
