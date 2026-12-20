// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import com.animesh.commerce.agent.AgentAnalysisClient;
import java.util.Map;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/** Asks the agent service to triage an event. Best effort: any failure means the event is stored unassessed. */
@Component
public class EventAssessor {
    private static final Logger LOG = LoggerFactory.getLogger(EventAssessor.class);
    private final AgentAnalysisClient agent;
    private final boolean enabled;

    public EventAssessor(AgentAnalysisClient agent,
                         @Value("${commerce.events.assessment-enabled:true}") boolean enabled) {
        this.agent = agent;
        this.enabled = enabled;
    }

    public Optional<EventAssessment> assess(OperationalEvent event) {
        if (!enabled) return Optional.empty();
        try {
            Map<String, Object> body = agent.assessEvent(Map.of(
                    "tenant_id", event.tenantId(),
                    "event_id", event.eventId(),
                    "source", event.source(),
                    "disruption_type", event.disruptionType(),
                    "entity_id", event.entityId(),
                    "summary", event.summary(),
                    "occurred_at", event.occurredAt().toString()));
            return Optional.ofNullable(EventAssessment.fromResponse(body));
        } catch (RuntimeException error) {
            LOG.info("Stored event {} without an ML assessment: {}", event.eventId(), error.getClass().getSimpleName());
            return Optional.empty();
        }
    }
}
