// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.animesh.commerce.agent.AgentAnalysisClient;
import com.animesh.commerce.events.CaseEvent;
import com.animesh.commerce.events.CaseEventRepository;
import com.animesh.commerce.idempotency.IdempotencyStore;
import java.time.Instant;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;

class CaseControllerTest {
    private DisruptionCaseRepository repository;
    private AgentAnalysisClient agent;
    private IdempotencyStore idempotency;
    private CaseEventRepository events;
    private CaseController controller;

    @BeforeEach
    void setUp() {
        repository = mock(DisruptionCaseRepository.class);
        agent = mock(AgentAnalysisClient.class);
        idempotency = mock(IdempotencyStore.class);
        events = mock(CaseEventRepository.class);
        controller = new CaseController(repository, agent, idempotency, events);
    }

    @Test
    void createsCaseWithTenantFromSignedToken() {
        Jwt jwt = jwt("tenant-a", "analyst-1");
        when(repository.save(any())).thenAnswer(call -> call.getArgument(0));
        var response = controller.create(new CaseController.CreateCase("supplier_delay", "Supplier delayed"), null, jwt);
        assertEquals(HttpStatus.CREATED, response.getStatusCode());
        var result = response.getBody();
        assertNotNull(result.id());
        assertEquals("tenant-a", captureSavedTenant());
        assertEquals("supplier_delay", result.disruptionType());
        assertEquals("OPEN", result.status());
    }

    private String captureSavedTenant() {
        var captor = org.mockito.ArgumentCaptor.forClass(DisruptionCase.class);
        verify(repository).save(captor.capture());
        return captor.getValue().getTenantId();
    }

    @Test
    void listIsAlwaysRestrictedToJwtTenant() {
        when(repository.findAllByTenantIdOrderByCreatedAtDesc("tenant-a")).thenReturn(List.of());
        assertTrue(controller.list(jwt("tenant-a", "analyst")).isEmpty());
        verify(repository).findAllByTenantIdOrderByCreatedAtDesc("tenant-a");
    }

    @Test
    void getReturnsOwnedCaseAndHidesCrossTenantCase() {
        DisruptionCase item = new DisruptionCase("case-1", "tenant-a", "carrier_outage", "Delay", "maker");
        when(repository.findById("case-1")).thenReturn(Optional.of(item));
        assertEquals("case-1", controller.get("case-1", jwt("tenant-a", "analyst")).id());
        assertThrows(CaseNotFoundException.class, () -> controller.get("case-1", jwt("tenant-b", "analyst")));
    }

    @Test
    void missingTenantClaimIsDenied() {
        Jwt jwt = Jwt.withTokenValue("test").header("alg", "none").subject("user").build();
        assertThrows(TenantScopeMissingException.class, () -> controller.list(jwt));
    }

    @Test
    void investigationBuildsPayloadFromTrustedCaseAndCallsAgent() {
        DisruptionCase item = new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late shipment", "maker");
        when(repository.findById("case-1")).thenReturn(Optional.of(item));
        when(agent.analyze(anyMap())).thenReturn(Map.of("status", "insufficient_evidence"));
        var input = new CaseController.InvestigationInput(
                List.of("sku-1"), "west", List.of(new CaseController.SignalInput(
                "supplier", "supplier-2", "late", "2026-12-20T05:00:00Z", Map.<String, Object>of("delay", 12))));
        assertEquals("insufficient_evidence", controller.investigate("case-1", input, jwt("tenant-a", "analyst"))
                .get("status"));
        verify(agent).analyze(argThat(payload -> "tenant-a".equals(payload.get("tenant_id"))));
    }

    @Test
    @SuppressWarnings("unchecked")
    void omittedSignalAttributesAreSentAsAnEmptyObject() {
        when(repository.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late shipment", "maker")));
        when(agent.analyze(anyMap())).thenReturn(Map.of("status", "insufficient_evidence"));
        var input = new CaseController.InvestigationInput(List.of("sku-1"), "west", List.of(
                new CaseController.SignalInput("carrier", "c-1", "late", "2026-12-20T05:00:00Z", null)));
        controller.investigate("case-1", input, jwt("tenant-a", "analyst"));
        verify(agent).analyze(argThat(payload -> {
            var signals = (List<Map<String, Object>>) payload.get("signals");
            return Map.of().equals(signals.get(0).get("attributes")) && "c-1".equals(signals.get(0).get("entity_id"));
        }));
    }

    @Test
    void investigationHidesCrossTenantCase() {
        when(repository.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late shipment", "maker")));
        var input = new CaseController.InvestigationInput(List.of("sku-1"), "west", List.of());
        assertThrows(CaseNotFoundException.class,
                () -> controller.investigate("case-1", input, jwt("tenant-b", "analyst")));
    }

    private static final String KEY = "key-12345678";

    @Test
    void firstRequestWithKeyCreatesAndRemembersTheCase() {
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.empty());
        when(repository.findByTenantIdAndIdempotencyKey("tenant-a", KEY)).thenReturn(Optional.empty());
        when(repository.saveAndFlush(any())).thenAnswer(call -> call.getArgument(0));
        var response = controller.create(new CaseController.CreateCase("supplier_delay", "Late"), KEY,
                jwt("tenant-a", "analyst"));
        assertEquals(HttpStatus.CREATED, response.getStatusCode());
        verify(idempotency).remember("tenant-a", KEY, response.getBody().id());
    }

    @Test
    void repeatedKeyReturnsTheEarlierCaseFromTheCache() {
        DisruptionCase earlier = new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "analyst", KEY, null);
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.of("case-1"));
        when(repository.findById("case-1")).thenReturn(Optional.of(earlier));
        var response = controller.create(new CaseController.CreateCase("supplier_delay", "Late"), KEY,
                jwt("tenant-a", "analyst"));
        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertEquals("true", response.getHeaders().getFirst("Idempotent-Replayed"));
        assertEquals("case-1", response.getBody().id());
        assertEquals(KEY, earlier.getIdempotencyKey());
        verify(repository, never()).saveAndFlush(any());
    }

    @Test
    void cacheEntryFromAnotherTenantIsIgnoredAndTheDatabaseDecides() {
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.of("case-9"));
        when(repository.findById("case-9")).thenReturn(Optional.of(
                new DisruptionCase("case-9", "tenant-b", "supplier_delay", "Late", "x")));
        DisruptionCase own = new DisruptionCase("case-2", "tenant-a", "supplier_delay", "Late", "analyst", KEY, null);
        when(repository.findByTenantIdAndIdempotencyKey("tenant-a", KEY)).thenReturn(Optional.of(own));
        var response = controller.create(new CaseController.CreateCase("supplier_delay", "Late"), KEY,
                jwt("tenant-a", "analyst"));
        assertEquals("case-2", response.getBody().id());
    }

    @Test
    void reusingAKeyForDifferentContentIsRejected() {
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.empty());
        when(repository.findByTenantIdAndIdempotencyKey("tenant-a", KEY)).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "analyst", KEY, null)));
        assertThrows(IdempotencyKeyReusedException.class, () -> controller.create(
                new CaseController.CreateCase("carrier_outage", "Late"), KEY, jwt("tenant-a", "analyst")));
        assertThrows(IdempotencyKeyReusedException.class, () -> controller.create(
                new CaseController.CreateCase("supplier_delay", "Different"), KEY, jwt("tenant-a", "analyst")));
    }

    @Test
    void lostInsertRaceReturnsTheWinningCase() {
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.empty());
        DisruptionCase winner = new DisruptionCase("case-3", "tenant-a", "supplier_delay", "Late", "other", KEY, null);
        when(repository.findByTenantIdAndIdempotencyKey("tenant-a", KEY))
                .thenReturn(Optional.empty(), Optional.of(winner));
        when(repository.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("duplicate"));
        var response = controller.create(new CaseController.CreateCase("supplier_delay", "Late"), KEY,
                jwt("tenant-a", "analyst"));
        assertEquals(HttpStatus.OK, response.getStatusCode());
        assertEquals("case-3", response.getBody().id());
    }

    @Test
    void integrityErrorWithoutAWinnerIsRethrown() {
        when(idempotency.find("tenant-a", KEY)).thenReturn(Optional.empty());
        when(repository.findByTenantIdAndIdempotencyKey("tenant-a", KEY)).thenReturn(Optional.empty());
        when(repository.saveAndFlush(any())).thenThrow(new DataIntegrityViolationException("other"));
        assertThrows(DataIntegrityViolationException.class, () -> controller.create(
                new CaseController.CreateCase("supplier_delay", "Late"), KEY, jwt("tenant-a", "analyst")));
    }

    @Test
    void malformedKeysAreRejected() {
        for (String bad : List.of("short", "has space in it", "x".repeat(101))) {
            assertThrows(InvalidIdempotencyKeyException.class, () -> controller.create(
                    new CaseController.CreateCase("supplier_delay", "Late"), bad, jwt("tenant-a", "analyst")));
        }
    }

    @Test
    void timelineListsTenantEventsAndHidesOtherTenants() {
        when(repository.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "carrier_outage", "Hub", "event-intake")));
        Instant at = Instant.parse("2026-12-20T05:00:00Z");
        CaseEvent assessed = new CaseEvent("e2", "case-1", "tenant-a", "evt-2", "carrier", "carrier_outage", "hub-7",
                "Hub flooded", at.plusSeconds(60));
        assessed.applyAssessment(new com.animesh.commerce.events.EventAssessment(
                "urgent", "carrier_outage", true, 0.91, true, "keyword + iforest"));
        when(events.findAllByTenantIdAndCaseIdOrderByOccurredAtAsc("tenant-a", "case-1")).thenReturn(List.of(
                new CaseEvent("e1", "case-1", "tenant-a", "evt-1", "carrier", "carrier_outage", "hub-7", "Hub closed", at),
                assessed));
        var timeline = controller.timeline("case-1", jwt("tenant-a", "analyst"));
        assertEquals(2, timeline.size());
        assertEquals(null, timeline.get(0).urgency());
        assertEquals("urgent", timeline.get(1).urgency());
        assertEquals("carrier_outage", timeline.get(1).triageCategory());
        assertEquals(true, timeline.get(1).triageCategoryMatches());
        assertEquals(0.91, timeline.get(1).anomalyScore());
        assertEquals(true, timeline.get(1).anomalous());
        assertEquals("evt-1", timeline.get(0).eventId());
        assertEquals("carrier_outage", timeline.get(0).eventType());
        assertEquals("carrier", timeline.get(0).source());
        assertEquals("hub-7", timeline.get(0).entityId());
        assertEquals(at, timeline.get(0).occurredAt());
        assertNotNull(timeline.get(0).receivedAt());
        assertThrows(CaseNotFoundException.class, () -> controller.timeline("case-1", jwt("tenant-b", "analyst")));
    }

    private static Jwt jwt(String tenant, String subject) {
        return Jwt.withTokenValue("test").header("alg", "none").subject(subject)
                .claim("tenant_id", tenant).build();
    }
}
