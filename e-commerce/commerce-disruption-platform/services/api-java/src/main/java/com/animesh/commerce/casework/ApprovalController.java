// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.policy.PolicyEngine;
import com.animesh.commerce.policy.PolicyViolationException;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** Human decision endpoint with tenant check, distinct approver, policy checks, and immutable outcome. */
@RestController
public class ApprovalController {
    private final DisruptionCaseRepository cases;
    private final ApprovalDecisionRepository decisions;
    private final PolicyEngine policy;

    public ApprovalController(DisruptionCaseRepository cases, ApprovalDecisionRepository decisions,
                              PolicyEngine policy) {
        this.cases = cases;
        this.decisions = decisions;
        this.policy = policy;
    }

    @PostMapping("/api/v1/cases/{caseId}/approvals")
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasRole('APPROVER')")
    public DecisionView decide(@PathVariable String caseId, @Valid @RequestBody DecisionRequest request,
                               @AuthenticationPrincipal Jwt jwt) {
        String tenant = jwt.getClaimAsString("tenant_id");
        if (tenant == null || tenant.isBlank()) throw new TenantScopeMissingException();
        DisruptionCase item = cases.findById(caseId)
                .filter(found -> found.getTenantId().equals(tenant))
                .orElseThrow(CaseNotFoundException::new);
        if (item.getCreatedBy().equals(jwt.getSubject())) throw new MakerCheckerConflictException();
        if (decisions.existsByCaseIdAndTenantId(caseId, tenant)) throw new ApprovalConflictException();
        String policyVersion = null;
        if ("APPROVED".equals(request.decision())) {
            if (request.actionType() == null || request.estimatedCost() == null) {
                throw new ApprovalDetailsMissingException();
            }
            PolicyEngine.PolicyResult result = policy.evaluate(tenant, request.actionType(), request.estimatedCost());
            if (!result.passed()) throw new PolicyViolationException(result.violations());
            policyVersion = result.version();
        }
        ApprovalDecision decision = decisions.save(new ApprovalDecision(
                "approval-" + UUID.randomUUID(), caseId, tenant, item.getCreatedBy(), jwt.getSubject(),
                request.decision(), request.reason(), request.actionType(), request.estimatedCost(), policyVersion));
        return DecisionView.from(decision);
    }

    /** actionType and estimatedCost are required to approve; a rejection may leave them out. */
    public record DecisionRequest(
            @NotBlank @Pattern(regexp = "APPROVED|REJECTED") String decision,
            @NotBlank @Size(max = 1000) String reason,
            @Pattern(regexp = "reroute_inventory|split_shipment|substitute_sku|hold_for_review") String actionType,
            @DecimalMin("0") @Digits(integer = 12, fraction = 2) BigDecimal estimatedCost) {
        public DecisionRequest(String decision, String reason) {
            this(decision, reason, null, null);
        }
    }

    public record DecisionView(String id, String caseId, String decision, String reason,
                               String checkerSubject, Instant decidedAt, String actionType,
                               BigDecimal estimatedCost, String policyVersion) {
        static DecisionView from(ApprovalDecision item) {
            return new DecisionView(item.getId(), item.getCaseId(), item.getDecision(), item.getReason(),
                    item.getCheckerSubject(), item.getDecidedAt(), item.getActionType(), item.getEstimatedCost(),
                    item.getPolicyVersion());
        }
    }
}
