// Author: Animesh Kumar Dubey
package com.animesh.commerce.outbox;

import com.animesh.commerce.casework.DisruptionCase;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import java.time.Clock;
import java.time.Instant;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/**
 * Saves messages in the same transaction as the change they describe: either both are stored or
 * neither is. {@link OutboxRelay} sends them afterwards.
 */
@Component
public class OutboxWriter {
    public static final String CASE_TOPIC = "commerce.case-events";
    private final OutboxRepository outbox;
    private final ObjectMapper json;
    private final Clock clock;
    private final Tracer tracer;
    private final boolean caseEvents;

    public OutboxWriter(OutboxRepository outbox, ObjectMapper json, Clock clock, Tracer tracer,
                        @Value("${commerce.events.enabled:false}") boolean caseEvents) {
        this.outbox = outbox;
        this.json = json;
        this.clock = clock;
        this.tracer = tracer;
        this.caseEvents = caseEvents;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void add(String aggregateId, String topic, String key, Object body) {
        outbox.save(new OutboxEvent(aggregateId, topic, key, json.writeValueAsString(body), traceParent(),
                clock.instant()));
    }

    private String traceParent() {
        Span span = tracer.currentSpan();
        return span == null ? null : "00-" + span.context().traceId() + "-" + span.context().spanId() + "-01";
    }

    /** Tells other systems that a case was opened, decided or closed. It carries no free text. */
    @Transactional(propagation = Propagation.MANDATORY)
    public void caseChanged(DisruptionCase item) {
        if (!caseEvents) return;
        add(item.getId(), CASE_TOPIC, item.getId(), new CaseChanged(1, UUID.randomUUID().toString(), item.getId(),
                item.getTenantId(), item.getDisruptionType(), item.getStatus().name(), clock.instant()));
    }

    /** Version 1 of the message on commerce.case-events. */
    public record CaseChanged(int schemaVersion, String eventId, String caseId, String tenantId,
                              String disruptionType, String status, Instant occurredAt) { }
}
