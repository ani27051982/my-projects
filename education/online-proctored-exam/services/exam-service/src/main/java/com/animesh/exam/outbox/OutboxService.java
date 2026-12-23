// Author: Animesh Kumar Dubey
package com.animesh.exam.outbox;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import java.time.Clock;
import java.time.Instant;
import java.util.Map;
import java.util.UUID;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

@Service
public class OutboxService {
    private final MongoTemplate mongo;
    private final ObjectMapper mapper;
    private final Clock clock;
    private final Tracer tracer;

    public OutboxService(MongoTemplate mongo, ObjectMapper mapper, Clock clock, Tracer tracer) {
        this.mongo = mongo;
        this.mapper = mapper;
        this.clock = clock;
        this.tracer = tracer;
    }

    /** Must run inside the transaction that changes the state, so that both happen or neither does. */
    @Transactional(propagation = Propagation.MANDATORY)
    public void enqueue(String topic, String aggregateId, String tenantId, Map<String, Object> payload) {
        Instant now = clock.instant();
        String eventId = UUID.randomUUID().toString();
        Map<String, Object> envelope = Map.of(
                "event_id", eventId, "tenant_id", tenantId,
                "aggregate_id", aggregateId, "event_type", topic, "schema_version", 1,
                "occurred_at", now.toString(), "payload", payload);
        mongo.insert(new OutboxEventDocument(eventId, topic, aggregateId, tenantId, mapper.writeValueAsString(envelope),
                traceParent(), now));
    }

    private String traceParent() {
        Span span = tracer.currentSpan();
        return span == null ? null : "00-" + span.context().traceId() + "-" + span.context().spanId() + "-01";
    }
}
