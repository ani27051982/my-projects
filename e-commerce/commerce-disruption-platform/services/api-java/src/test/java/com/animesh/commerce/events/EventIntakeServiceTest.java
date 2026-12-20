// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.commerce.casework.DisruptionCase;
import com.animesh.commerce.casework.DisruptionCaseRepository;
import jakarta.validation.Validation;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.dao.DataIntegrityViolationException;
import tools.jackson.databind.json.JsonMapper;

class EventIntakeServiceTest {
    private static final Instant NOW = Instant.parse("2026-12-20T06:00:00Z");
    private DisruptionCaseRepository cases;
    private CaseEventRepository events;
    private EventIntakeService service;

    @BeforeEach
    void setUp() {
        cases = mock(DisruptionCaseRepository.class);
        events = mock(CaseEventRepository.class);
        service = new EventIntakeService(cases, events, Validation.buildDefaultValidatorFactory().getValidator(),
                JsonMapper.builder().findAndAddModules().build(), Duration.ofDays(7), Clock.fixed(NOW, ZoneOffset.UTC));
    }

    static String json(String eventId, String occurredAt, String correlation) {
        return "{\"schemaVersion\":1,\"eventId\":\"" + eventId + "\",\"tenantId\":\"tenant-a\",\"source\":\"carrier\","
                + "\"disruptionType\":\"carrier_outage\",\"entityId\":\"hub-7\",\"summary\":\"Hub closed\","
                + "\"occurredAt\":\"" + occurredAt + "\"" + (correlation == null ? "" : ",\"correlationKey\":\""
                + correlation + "\"") + "}";
    }

    @Test
    void parsesAValidEvent() {
        OperationalEvent event = service.parse(json("evt-1", "2026-12-20T05:00:00Z", null));
        assertEquals("evt-1", event.eventId());
        assertEquals(Instant.parse("2026-12-20T05:00:00Z"), event.occurredAt());
    }

    @Test
    void rejectsEventsThatCanNeverSucceed() {
        assertThrows(InvalidEventException.class, () -> service.parse("not json"));
        assertThrows(InvalidEventException.class, () -> service.parse("null"));
        var error = assertThrows(InvalidEventException.class, () -> service.parse(
                json("evt-1", "2026-12-20T05:00:00Z", null).replace("\"schemaVersion\":1", "\"schemaVersion\":2")
                        .replace("carrier_outage", "meteor")));
        assertEquals("Invalid event fields: disruptionType, schemaVersion", error.getMessage());
        assertThrows(InvalidEventException.class, () -> service.parse(json("evt-1", "2026-12-01T00:00:00Z", null)));
        assertThrows(InvalidEventException.class, () -> service.parse(json("evt-1", "2026-12-20T07:00:00Z", null)));
    }

    @Test
    void newEventOpensACaseAndAddsItToTheTimeline() {
        when(cases.save(any())).thenAnswer(call -> call.getArgument(0));
        assertTrue(service.process(service.parse(json("evt-1", "2026-12-20T05:00:00Z", " "))));
        ArgumentCaptor<DisruptionCase> created = ArgumentCaptor.forClass(DisruptionCase.class);
        verify(cases).save(created.capture());
        assertEquals("tenant-a", created.getValue().getTenantId());
        assertEquals(EventIntakeService.EVENT_MAKER, created.getValue().getCreatedBy());
        assertEquals(null, created.getValue().getCorrelationKey());
        ArgumentCaptor<CaseEvent> stored = ArgumentCaptor.forClass(CaseEvent.class);
        verify(events).saveAndFlush(stored.capture());
        assertEquals(created.getValue().getId(), stored.getValue().getCaseId());
        assertEquals("carrier_outage", stored.getValue().getEventType());
        assertEquals("hub-7", stored.getValue().getEntityId());
        assertEquals("evt-1", stored.getValue().getEventId());
        assertEquals("tenant-a", stored.getValue().getTenantId());
    }

    @Test
    void correlatedEventJoinsTheOpenCase() {
        DisruptionCase open = new DisruptionCase("case-1", "tenant-a", "carrier_outage", "Hub", "event-intake", null,
                "shipment-9");
        when(cases.findFirstByTenantIdAndCorrelationKeyAndStatusOrderByCreatedAtDesc("tenant-a", "shipment-9", "OPEN"))
                .thenReturn(Optional.of(open));
        assertTrue(service.process(service.parse(json("evt-2", "2026-12-20T05:00:00Z", "shipment-9"))));
        verify(cases, never()).save(any());
    }

    @Test
    void correlatedEventWithoutAnOpenCaseOpensOneWithTheKey() {
        when(cases.findFirstByTenantIdAndCorrelationKeyAndStatusOrderByCreatedAtDesc("tenant-a", "shipment-9", "OPEN"))
                .thenReturn(Optional.empty());
        when(cases.save(any())).thenAnswer(call -> call.getArgument(0));
        service.process(service.parse(json("evt-3", "2026-12-20T05:00:00Z", "shipment-9")));
        ArgumentCaptor<DisruptionCase> created = ArgumentCaptor.forClass(DisruptionCase.class);
        verify(cases).save(created.capture());
        assertEquals("shipment-9", created.getValue().getCorrelationKey());
    }

    @Test
    void repeatedEventIsSkippedAndARaceIsReported() {
        when(events.existsByTenantIdAndEventId("tenant-a", "evt-1")).thenReturn(true);
        assertFalse(service.process(service.parse(json("evt-1", "2026-12-20T05:00:00Z", null))));
        when(cases.save(any())).thenAnswer(call -> call.getArgument(0));
        when(events.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("dup"));
        assertThrows(EventIntakeService.DuplicateEventException.class,
                () -> service.process(service.parse(json("evt-4", "2026-12-20T05:00:00Z", null))));
    }

    @Test
    void listenerSkipsDuplicatesQuietly() {
        EventIntakeService intake = mock(EventIntakeService.class);
        OperationalEvent event = service.parse(json("evt-5", "2026-12-20T05:00:00Z", null));
        when(intake.parse("a")).thenReturn(event);
        when(intake.process(event, null)).thenReturn(true, false)
                .thenThrow(new EventIntakeService.DuplicateEventException());
        EventAssessor assessor = mock(EventAssessor.class);
        when(assessor.assess(event)).thenReturn(Optional.empty());
        EventIntakeListener listener = new EventIntakeListener(intake, assessor);
        listener.onEvent("a");
        listener.onEvent("a");
        listener.onEvent("a");
        verify(intake, org.mockito.Mockito.times(3)).process(event, null);
    }

    @Test
    void listenerStoresTheAssessmentWithTheEvent() {
        when(cases.save(any())).thenAnswer(call -> call.getArgument(0));
        OperationalEvent event = service.parse(json("evt-6", "2026-12-20T05:00:00Z", null));
        EventAssessment assessment = new EventAssessment("urgent", "carrier_outage", true, 0.82, true, "keyword + if");
        EventAssessor assessor = mock(EventAssessor.class);
        when(assessor.assess(event)).thenReturn(Optional.of(assessment));
        EventIntakeService spyService = org.mockito.Mockito.spy(service);
        org.mockito.Mockito.doReturn(event).when(spyService).parse("raw");
        new EventIntakeListener(spyService, assessor).onEvent("raw");
        ArgumentCaptor<CaseEvent> stored = ArgumentCaptor.forClass(CaseEvent.class);
        verify(events).saveAndFlush(stored.capture());
        CaseEvent entry = stored.getValue();
        assertEquals("urgent", entry.getTriageUrgency());
        assertEquals("carrier_outage", entry.getTriageCategory());
        assertTrue(entry.getTriageCategoryMatches());
        assertEquals(0.82, entry.getAnomalyScore());
        assertTrue(entry.getAnomalous());
        assertEquals("keyword + if", entry.getAssessedBy());
    }

    @Test
    void eventsWithoutAnAssessmentStayUnassessed() {
        when(cases.save(any())).thenAnswer(call -> call.getArgument(0));
        service.process(service.parse(json("evt-7", "2026-12-20T05:00:00Z", null)));
        ArgumentCaptor<CaseEvent> stored = ArgumentCaptor.forClass(CaseEvent.class);
        verify(events).saveAndFlush(stored.capture());
        assertEquals(null, stored.getValue().getTriageUrgency());
        assertEquals(null, stored.getValue().getAnomalous());
    }
}
