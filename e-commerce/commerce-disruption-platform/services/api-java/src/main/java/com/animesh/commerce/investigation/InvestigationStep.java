// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import jakarta.persistence.Embeddable;
import jakarta.persistence.EmbeddedId;
import jakarta.persistence.Entity;
import jakarta.persistence.Table;
import java.io.Serializable;
import java.time.Instant;

/** One thing an agent did, shown live while the investigation runs. */
@Entity
@Table(name = "investigation_step")
public class InvestigationStep {
    @EmbeddedId private Key key;
    private String agent;
    private String kind;
    private String text;
    private Instant createdAt;

    protected InvestigationStep() { }

    public InvestigationStep(String investigationId, int seq, String agent, String kind, String text, Instant now) {
        this.key = new Key(investigationId, seq);
        this.agent = agent;
        this.kind = kind;
        this.text = text;
        this.createdAt = now;
    }

    /** The same step sent twice has the same key, so it is stored once. */
    @Embeddable
    public record Key(String investigationId, int seq) implements Serializable { }

    public int getSeq() { return key.seq(); }
    public String getAgent() { return agent; }
    public String getKind() { return kind; }
    public String getText() { return text; }
    public Instant getCreatedAt() { return createdAt; }
}
