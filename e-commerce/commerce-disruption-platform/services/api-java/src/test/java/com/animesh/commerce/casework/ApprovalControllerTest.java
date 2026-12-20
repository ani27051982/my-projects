// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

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
        controller = new ApprovalController(cases, decisions);
    }

    @Test
    void recordsApprovalByDistinctChecker() {
        when(cases.findById("case-1")).thenReturn(Optional.of(
                new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker")));
        when(decisions.save(any())).thenAnswer(call -> call.getArgument(0));
        var result = controller.decide("case-1", new ApprovalController.DecisionRequest("APPROVED", "Policy checked"),
                jwt("tenant-a", "checker"));
        assertEquals("APPROVED", result.decision());
        assertEquals("checker", result.checkerSubject());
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

    private static Jwt jwt(String tenant, String subject) {
        return Jwt.withTokenValue("test").header("alg", "none").subject(subject)
                .claim("tenant_id", tenant).build();
    }
}
