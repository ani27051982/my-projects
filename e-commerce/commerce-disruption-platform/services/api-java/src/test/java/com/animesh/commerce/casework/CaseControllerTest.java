// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.animesh.commerce.agent.AgentAnalysisClient;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;

class CaseControllerTest {
    private DisruptionCaseRepository repository;
    private AgentAnalysisClient agent;
    private CaseController controller;

    @BeforeEach
    void setUp() {
        repository = mock(DisruptionCaseRepository.class);
        agent = mock(AgentAnalysisClient.class);
        controller = new CaseController(repository, agent);
    }

    @Test
    void createsCaseWithTenantFromSignedToken() {
        Jwt jwt = jwt("tenant-a", "analyst-1");
        when(repository.save(any())).thenAnswer(call -> call.getArgument(0));
        var result = controller.create(new CaseController.CreateCase("supplier_delay", "Supplier delayed"), jwt);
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

    private static Jwt jwt(String tenant, String subject) {
        return Jwt.withTokenValue("test").header("alg", "none").subject(subject)
                .claim("tenant_id", tenant).build();
    }
}
