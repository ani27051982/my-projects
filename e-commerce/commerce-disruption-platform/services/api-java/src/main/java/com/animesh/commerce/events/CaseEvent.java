// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Instant;

/** One operational event attached to a case's timeline; (tenant, event id) is unique. */
@Entity
@Table(name = "case_event")
public class CaseEvent {
    @Id private String id;
    @Column(nullable = false) private String caseId;
    @Column(nullable = false) private String tenantId;
    @Column(nullable = false) private String eventId;
    @Column(nullable = false) private String source;
    @Column(nullable = false) private String eventType;
    @Column(nullable = false) private String entityId;
    @Column(nullable = false, length = 4000) private String summary;
    @Column(nullable = false) private Instant occurredAt;
    @Column(nullable = false) private Instant receivedAt;
    private String triageUrgency;
    private String triageCategory;
    private Boolean triageCategoryMatches;
    private Double anomalyScore;
    private Boolean anomalous;
    private String assessedBy;

    protected CaseEvent() { }

    public CaseEvent(String id, String caseId, String tenantId, String eventId, String source, String eventType,
                     String entityId, String summary, Instant occurredAt) {
        this.id = id;
        this.caseId = caseId;
        this.tenantId = tenantId;
        this.eventId = eventId;
        this.source = source;
        this.eventType = eventType;
        this.entityId = entityId;
        this.summary = summary;
        this.occurredAt = occurredAt;
        this.receivedAt = Instant.now();
    }

    /** Records the advisory ML assessment; a null assessment leaves the event unassessed. */
    public void applyAssessment(EventAssessment assessment) {
        if (assessment == null) return;
        this.triageUrgency = assessment.urgency();
        this.triageCategory = assessment.category();
        this.triageCategoryMatches = assessment.categoryMatchesDeclared();
        this.anomalyScore = assessment.anomalyScore();
        this.anomalous = assessment.anomalous();
        this.assessedBy = assessment.assessedBy();
    }

    public String getId() { return id; }
    public String getCaseId() { return caseId; }
    public String getTenantId() { return tenantId; }
    public String getEventId() { return eventId; }
    public String getSource() { return source; }
    public String getEventType() { return eventType; }
    public String getEntityId() { return entityId; }
    public String getSummary() { return summary; }
    public Instant getOccurredAt() { return occurredAt; }
    public Instant getReceivedAt() { return receivedAt; }
    public String getTriageUrgency() { return triageUrgency; }
    public String getTriageCategory() { return triageCategory; }
    public Boolean getTriageCategoryMatches() { return triageCategoryMatches; }
    public Double getAnomalyScore() { return anomalyScore; }
    public Boolean getAnomalous() { return anomalous; }
    public String getAssessedBy() { return assessedBy; }
}
