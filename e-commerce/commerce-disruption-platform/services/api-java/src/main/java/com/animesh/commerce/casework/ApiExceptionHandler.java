// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.investigation.InvestigationController.InvestigationNotFoundException;
import com.animesh.commerce.investigation.InvestigationService.AlreadyRunningException;
import com.animesh.commerce.knowledge.KnowledgeController.VersionConflictException;
import com.animesh.commerce.policy.PolicyViolationException;
import com.animesh.commerce.security.Caller.TenantMissingException;
import java.util.Map;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.OptimisticLockingFailureException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.HandlerMethodValidationException;

/** Produces stable, non-sensitive error payloads. Every one has a code that a client can act on. */
@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger LOG = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler({CaseNotFoundException.class, InvestigationNotFoundException.class})
    ResponseEntity<Map<String, Object>> notFound(RuntimeException error) {
        return answer(HttpStatus.NOT_FOUND,
                error instanceof CaseNotFoundException ? "CASE_NOT_FOUND" : "INVESTIGATION_NOT_FOUND");
    }

    @ExceptionHandler(TenantMissingException.class)
    ResponseEntity<Map<String, Object>> missingTenant() {
        return answer(HttpStatus.FORBIDDEN, "TENANT_SCOPE_REQUIRED");
    }

    @ExceptionHandler({MethodArgumentNotValidException.class, HandlerMethodValidationException.class})
    ResponseEntity<Map<String, Object>> invalidRequest() {
        return answer(HttpStatus.BAD_REQUEST, "INVALID_REQUEST");
    }

    @ExceptionHandler(InvalidIdempotencyKeyException.class)
    ResponseEntity<Map<String, Object>> invalidIdempotencyKey() {
        return answer(HttpStatus.BAD_REQUEST, "INVALID_IDEMPOTENCY_KEY");
    }

    @ExceptionHandler(IdempotencyKeyReusedException.class)
    ResponseEntity<Map<String, Object>> idempotencyKeyReused() {
        return answer(HttpStatus.UNPROCESSABLE_CONTENT, "IDEMPOTENCY_KEY_REUSED");
    }

    @ExceptionHandler(MakerCheckerConflictException.class)
    ResponseEntity<Map<String, Object>> makerCheckerConflict() {
        return answer(HttpStatus.FORBIDDEN, "MAKER_CHECKER_SEPARATION_REQUIRED");
    }

    @ExceptionHandler(ApprovalConflictException.class)
    ResponseEntity<Map<String, Object>> approvalConflict() {
        return answer(HttpStatus.CONFLICT, "DECISION_ALREADY_RECORDED");
    }

    @ExceptionHandler(ApprovalDetailsMissingException.class)
    ResponseEntity<Map<String, Object>> approvalDetailsMissing() {
        return answer(HttpStatus.BAD_REQUEST, "APPROVAL_DETAILS_REQUIRED");
    }

    @ExceptionHandler(EvidenceNotSeenException.class)
    ResponseEntity<Map<String, Object>> evidenceNotSeen() {
        return answer(HttpStatus.CONFLICT, "NEWER_INVESTIGATION_EXISTS");
    }

    @ExceptionHandler({CaseStatusException.class, OptimisticLockingFailureException.class})
    ResponseEntity<Map<String, Object>> wrongStatus() {
        return answer(HttpStatus.CONFLICT, "CASE_STATUS_CONFLICT");
    }

    @ExceptionHandler(AlreadyRunningException.class)
    ResponseEntity<Map<String, Object>> alreadyRunning() {
        return answer(HttpStatus.CONFLICT, "INVESTIGATION_RUNNING");
    }

    @ExceptionHandler(VersionConflictException.class)
    ResponseEntity<Map<String, Object>> versionConflict() {
        return answer(HttpStatus.CONFLICT, "DOCUMENT_VERSION_CONFLICT");
    }

    @ExceptionHandler(PolicyViolationException.class)
    ResponseEntity<Map<String, Object>> policyViolation(PolicyViolationException error) {
        return ResponseEntity.unprocessableContent().body(
                Map.of("code", "POLICY_CHECK_FAILED", "violations", error.getViolations()));
    }

    /** The database is away. Nothing was saved, so the same request may simply be sent again. */
    @ExceptionHandler({CannotCreateTransactionException.class, DataAccessResourceFailureException.class,
            TransientDataAccessException.class})
    ResponseEntity<Map<String, Object>> databaseAway(RuntimeException error) {
        LOG.error("The database can't be reached: {}", error.getMessage());
        return ResponseEntity.status(HttpStatus.SERVICE_UNAVAILABLE).header(HttpHeaders.RETRY_AFTER, "10")
                .body(Map.of("code", "TEMPORARILY_UNAVAILABLE", "retryable", true));
    }

    private static ResponseEntity<Map<String, Object>> answer(HttpStatus status, String code) {
        return ResponseEntity.status(status).body(Map.of("code", code));
    }
}
