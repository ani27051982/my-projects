// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import java.util.Map;
import com.animesh.commerce.agent.AgentRequestRejectedException;
import com.animesh.commerce.agent.AgentUnavailableException;
import com.animesh.commerce.policy.PolicyViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/** Produces stable, non-sensitive error payloads for expected API failures. */
@RestControllerAdvice
public class ApiExceptionHandler {
    @ExceptionHandler(CaseNotFoundException.class)
    ResponseEntity<Map<String, String>> notFound() {
        return ResponseEntity.status(HttpStatus.NOT_FOUND).body(Map.of("code", "CASE_NOT_FOUND"));
    }

    @ExceptionHandler({TenantScopeMissingException.class,
            com.animesh.commerce.knowledge.KnowledgeController.KnowledgeTenantMissingException.class})
    ResponseEntity<Map<String, String>> missingTenant() {
        return ResponseEntity.status(HttpStatus.FORBIDDEN).body(Map.of("code", "TENANT_SCOPE_REQUIRED"));
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    ResponseEntity<Map<String, String>> invalidRequest() {
        return ResponseEntity.badRequest().body(Map.of("code", "INVALID_REQUEST"));
    }

    @ExceptionHandler(AgentUnavailableException.class)
    ResponseEntity<Map<String, Object>> agentUnavailable() {
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).body(
                Map.of("code", "ANALYSIS_SERVICE_UNAVAILABLE", "retryable", true));
    }

    @ExceptionHandler(AgentRequestRejectedException.class)
    ResponseEntity<Map<String, Object>> agentRejected() {
        return ResponseEntity.unprocessableContent().body(
                Map.of("code", "ANALYSIS_REQUEST_REJECTED", "retryable", false));
    }

    @ExceptionHandler(MakerCheckerConflictException.class)
    ResponseEntity<Map<String, String>> makerCheckerConflict() {
        return ResponseEntity.status(HttpStatus.FORBIDDEN)
                .body(Map.of("code", "MAKER_CHECKER_SEPARATION_REQUIRED"));
    }

    @ExceptionHandler(ApprovalConflictException.class)
    ResponseEntity<Map<String, String>> approvalConflict() {
        return ResponseEntity.status(HttpStatus.CONFLICT).body(Map.of("code", "DECISION_ALREADY_RECORDED"));
    }

    @ExceptionHandler(InvalidIdempotencyKeyException.class)
    ResponseEntity<Map<String, String>> invalidIdempotencyKey() {
        return ResponseEntity.badRequest().body(Map.of("code", "INVALID_IDEMPOTENCY_KEY"));
    }

    @ExceptionHandler(IdempotencyKeyReusedException.class)
    ResponseEntity<Map<String, String>> idempotencyKeyReused() {
        return ResponseEntity.unprocessableContent().body(Map.of("code", "IDEMPOTENCY_KEY_REUSED"));
    }

    @ExceptionHandler(ApprovalDetailsMissingException.class)
    ResponseEntity<Map<String, String>> approvalDetailsMissing() {
        return ResponseEntity.badRequest().body(Map.of("code", "APPROVAL_DETAILS_REQUIRED"));
    }

    @ExceptionHandler(PolicyViolationException.class)
    ResponseEntity<Map<String, Object>> policyViolation(PolicyViolationException error) {
        return ResponseEntity.unprocessableContent().body(
                Map.of("code", "POLICY_CHECK_FAILED", "violations", error.getViolations()));
    }
}
