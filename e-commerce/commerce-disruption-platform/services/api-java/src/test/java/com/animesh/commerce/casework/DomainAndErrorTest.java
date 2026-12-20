// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.junit.jupiter.api.Assertions.*;

import com.animesh.commerce.agent.AgentUnavailableException;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;

class DomainAndErrorTest {
    @Test
    void caseAndApprovalRecordsRetainAuditFields() {
        DisruptionCase item = new DisruptionCase("case-1", "tenant-a", "supplier_delay", "Late", "maker");
        assertEquals("tenant-a", item.getTenantId());
        assertEquals("maker", item.getCreatedBy());
        assertEquals("OPEN", item.getStatus());
        assertNotNull(item.getCreatedAt());

        ApprovalDecision decision = new ApprovalDecision(
                "decision-1", "case-1", "tenant-a", "maker", "checker", "APPROVED", "Reviewed");
        assertEquals("decision-1", decision.getId());
        assertEquals("case-1", decision.getCaseId());
        assertEquals("tenant-a", decision.getTenantId());
        assertEquals("maker", decision.getMakerSubject());
        assertEquals("checker", decision.getCheckerSubject());
        assertEquals("APPROVED", decision.getDecision());
        assertEquals("Reviewed", decision.getReason());
        assertNotNull(decision.getDecidedAt());
    }

    @Test
    void mapsExpectedFailuresToSafeHttpPayloads() {
        ApiExceptionHandler handler = new ApiExceptionHandler();
        assertEquals(HttpStatus.NOT_FOUND, handler.notFound().getStatusCode());
        assertEquals("CASE_NOT_FOUND", handler.notFound().getBody().get("code"));
        assertEquals(HttpStatus.FORBIDDEN, handler.missingTenant().getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, handler.makerCheckerConflict().getStatusCode());
        assertEquals(HttpStatus.CONFLICT, handler.approvalConflict().getStatusCode());
        assertEquals(HttpStatus.SERVICE_UNAVAILABLE, handler.agentUnavailable().getStatusCode());
        assertEquals(Boolean.TRUE, handler.agentUnavailable().getBody().get("retryable"));
        assertNotNull(new AgentUnavailableException());
        assertEquals(HttpStatus.UNPROCESSABLE_CONTENT, handler.agentRejected().getStatusCode());
        assertEquals(Boolean.FALSE, handler.agentRejected().getBody().get("retryable"));
        assertEquals(HttpStatus.BAD_REQUEST, handler.invalidRequest().getStatusCode());
        assertEquals("INVALID_IDEMPOTENCY_KEY", handler.invalidIdempotencyKey().getBody().get("code"));
        assertEquals(HttpStatus.UNPROCESSABLE_CONTENT, handler.idempotencyKeyReused().getStatusCode());
        assertEquals("APPROVAL_DETAILS_REQUIRED", handler.approvalDetailsMissing().getBody().get("code"));
        var policy = handler.policyViolation(
                new com.animesh.commerce.policy.PolicyViolationException(java.util.List.of("too costly")));
        assertEquals(HttpStatus.UNPROCESSABLE_CONTENT, policy.getStatusCode());
        assertEquals(java.util.List.of("too costly"), policy.getBody().get("violations"));
    }
}
