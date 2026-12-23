// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.time.Instant;

/** What really happened after the decision. The forecaster and the risk model learn from it. */
@Entity
@Table(name = "case_outcome")
public class CaseOutcome {
    @Id private String caseId;
    private String tenantId;
    private Double stockoutHours;
    private double delayHours;
    private String notes;
    private String recordedBy;
    private Instant recordedAt;

    protected CaseOutcome() { }

    public CaseOutcome(DisruptionCase item, Double stockoutHours, double delayHours, String notes, String recordedBy,
                       Instant now) {
        this.caseId = item.getId();
        this.tenantId = item.getTenantId();
        this.stockoutHours = stockoutHours;
        this.delayHours = delayHours;
        this.notes = notes;
        this.recordedBy = recordedBy;
        this.recordedAt = now;
    }

    /** Hours until the stock ran out, or null when it did not. */
    public Double getStockoutHours() { return stockoutHours; }
    public double getDelayHours() { return delayHours; }
    public String getNotes() { return notes; }
    public String getRecordedBy() { return recordedBy; }
    public Instant getRecordedAt() { return recordedAt; }
}
