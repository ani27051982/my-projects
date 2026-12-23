// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import com.animesh.commerce.casework.CaseService;
import com.animesh.commerce.casework.DisruptionCase;
import com.animesh.commerce.casework.DisruptionCaseRepository;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.Validator;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Set;
import java.util.UUID;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.ObjectMapper;

/** Turns validated operational events into cases and case timeline entries, exactly once per event id. */
@Service
public class EventIntakeService {
    public static final String EVENT_MAKER = "event-intake";

    private final DisruptionCaseRepository cases;
    private final CaseService service;
    private final CaseEventRepository events;
    private final Validator validator;
    private final ObjectMapper mapper;
    private final Duration maxAge;
    private final Clock clock;

    public EventIntakeService(DisruptionCaseRepository cases, CaseService service, CaseEventRepository events, Validator validator,
                              ObjectMapper mapper, @Value("${commerce.events.max-age:P7D}") Duration maxAge,
                              Clock clock) {
        this.cases = cases;
        this.service = service;
        this.events = events;
        this.validator = validator;
        this.mapper = mapper;
        this.maxAge = maxAge;
        this.clock = clock;
    }

    /** Parses and validates a raw Kafka record value; throws InvalidEventException when it never can work. */
    public OperationalEvent parse(String json) {
        OperationalEvent event;
        try {
            event = mapper.readValue(json, OperationalEvent.class);
        } catch (JacksonException error) {
            throw new InvalidEventException("Event is not valid JSON for schema version 1");
        }
        if (event == null) throw new InvalidEventException("Event is empty");
        Set<ConstraintViolation<OperationalEvent>> violations = validator.validate(event);
        if (!violations.isEmpty()) {
            throw new InvalidEventException("Invalid event fields: " + violations.stream()
                    .map(item -> item.getPropertyPath().toString()).sorted().collect(Collectors.joining(", ")));
        }
        Instant now = clock.instant();
        if (event.occurredAt().isBefore(now.minus(maxAge)) || event.occurredAt().isAfter(now.plusSeconds(300))) {
            throw new InvalidEventException("Event time is outside the accepted window");
        }
        return event;
    }

    /**
     * Records the event once, with its advisory ML assessment when there is one. Returns false when the
     * same tenant and event id was already processed.
     */
    @Transactional
    public boolean process(OperationalEvent event, EventAssessment assessment) {
        if (events.existsByTenantIdAndEventId(event.tenantId(), event.eventId())) return false;
        DisruptionCase target = null;
        if (blankToNull(event.correlationKey()) != null) {
            cases.lockCorrelation(event.tenantId(), event.correlationKey());
            target = cases.findFirstByTenantIdAndCorrelationKeyAndStatusOrderByCreatedAtDesc(
                    event.tenantId(), event.correlationKey(), DisruptionCase.Status.OPEN).orElse(null);
        }
        if (target == null) {
            target = service.open(new DisruptionCase("case-" + UUID.randomUUID(), event.tenantId(),
                    event.disruptionType(), event.summary(), EVENT_MAKER, null, blankToNull(event.correlationKey()),
                    clock.instant()));
        }
        try {
            CaseEvent entry = new CaseEvent("event-" + UUID.randomUUID(), target.getId(), event.tenantId(),
                    event.eventId(), event.source(), event.disruptionType(), event.entityId(), event.summary(),
                    event.occurredAt());
            entry.applyAssessment(assessment);
            events.saveAndFlush(entry);
        } catch (DataIntegrityViolationException duplicate) {
            // A parallel consumer stored the same event first; the transaction rolls back any new case.
            throw new DuplicateEventException();
        }
        return true;
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value;
    }

    /** Signals a lost race on the same event id; the listener treats it as already processed. */
    public static class DuplicateEventException extends RuntimeException { }
}
