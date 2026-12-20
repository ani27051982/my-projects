// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.animesh.commerce.policy.PolicyEngine;
import com.animesh.commerce.policy.PolicyProperties;
import com.animesh.commerce.policy.PolicyViolationException;
import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;

class ApprovalControllerTest {
    private DisruptionCaseRepository cases;
    private ApprovalDecisionRepository decisions;
    private ApprovalController controller;

    @BeforeEach
    void setup() {
        cases = mock(DisruptionCaseRepository.class);
        decisions = mock(ApprovalDecisionRepository.class);
        PolicyProperties properties = new PolicyProperties("v-test",
                new PolicyProperties.Rules(List.of("reroute_inventory", "hold_for_review"), new BigDecimal("1000")),
                Map.of());
        controller = new ApprovalController(cases, decisions, new PolicyEngine(properties));
    }

    @Test
    void recordsApprovalByDistinctChecker() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        when(decisions.save(any())).thenAnswer(call -> call.getArgument(0));
        var result = controller.decide("case-1", new ApprovalController.DecisionRequest("APPROVED", "Policy checked",
                "reroute_inventory", new BigDecimal("250.00")), jwt("tenant-a", "checker"));
        assertEquals("APPROVED", result.decision());
        assertEquals("checker", result.checkerSubject());
        assertEquals("reroute_inventory", result.actionType());
        assertEquals(new BigDecimal("250.00"), result.estimatedCost());
        assertEquals("v-test", result.policyVersion());
    }

    @Test
    void rejectsMakerAsChecker() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        assertThrows(MakerCheckerConflictException.class,
                () -> controller.decide("case-1", new ApprovalController.DecisionRequest("APPROVED", "reason"),
                        jwt("tenant-a", "maker")));
    }

    @Test
    void rejectsDuplicateDecision() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        when(decisions.existsByCaseIdAndTenantId("case-1", "tenant-a")).thenReturn(true);
        assertThrows(ApprovalConflictException.class,
                () -> controller.decide("case-1", new ApprovalController.DecisionRequest("REJECTED", "reason"),
                        jwt("tenant-a", "checker")));
    }

    @Test
    void tenantScopeAndCaseOwnershipAreRequired() {
        Jwt missing = Jwt.withTokenValue("test").header("alg", "none").subject("checker").build();
        assertThrows(TenantScopeMissingException.class,
                () -> controller.decide("case-1", new ApprovalController.DecisionRequest("APPROVED", "reason"), missing));
        when(cases.findById("case-1")).thenReturn(Optional.empty());
        assertThrows(CaseNotFoundException.class,
                () -> controller.decide("case-1", new ApprovalController.DecisionRequest("APPROVED", "reason"),
                        jwt("tenant-a", "checker")));
    }

    @Test
    void approvalNeedsAnActionAndACost() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        assertThrows(ApprovalDetailsMissingException.class, () -> controller.decide("case-1",
                new ApprovalController.DecisionRequest("APPROVED", "ok"), jwt("tenant-a", "checker")));
        assertThrows(ApprovalDetailsMissingException.class, () -> controller.decide("case-1",
                new ApprovalController.DecisionRequest("APPROVED", "ok", "reroute_inventory", null),
                jwt("tenant-a", "checker")));
        verify(decisions, never()).save(any());
    }

    @Test
    void policyViolationsBlockTheApproval() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        var error = assertThrows(PolicyViolationException.class, () -> controller.decide("case-1",
                new ApprovalController.DecisionRequest("APPROVED", "ok", "split_shipment", new BigDecimal("5000")),
                jwt("tenant-a", "checker")));
        assertEquals(2, error.getViolations().size());
        verify(decisions, never()).save(any());
    }

    @Test
    void rejectionSkipsPolicyAndRecordsNoPolicyVersion() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        when(decisions.save(any())).thenAnswer(call -> call.getArgument(0));
        var result = controller.decide("case-1", new ApprovalController.DecisionRequest("REJECTED", "Too costly",
                "split_shipment", new BigDecimal("9999")), jwt("tenant-a", "checker"));
        assertEquals("REJECTED", result.decision());
        assertNull(result.policyVersion());
    }

    private static Jwt jwt(String tenant, String subject) {
        return Jwt.withTokenValue("test").header("alg", "none").subject(subject)
                .claim("tenant_id", tenant).build();
    }
}
