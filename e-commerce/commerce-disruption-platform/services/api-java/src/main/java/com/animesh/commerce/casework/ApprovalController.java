// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.investigation.Investigation;
import com.animesh.commerce.investigation.InvestigationRepository;
import com.animesh.commerce.policy.PolicyEngine;
import com.animesh.commerce.policy.PolicyViolationException;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** The human decision, by a second person and within policy, and later what came of it. */
@RestController
public class ApprovalController {
    private final CaseAccess access;
    private final CaseService service;
    private final ApprovalDecisionRepository decisions;
    private final InvestigationRepository investigations;
    private final PolicyEngine policy;
    private final Clock clock;

    public ApprovalController(CaseAccess access, CaseService service, ApprovalDecisionRepository decisions,
                              InvestigationRepository investigations, PolicyEngine policy, Clock clock) {
        this.access = access;
        this.service = service;
        this.decisions = decisions;
        this.investigations = investigations;
        this.policy = policy;
        this.clock = clock;
    }

    @PostMapping("/api/v1/cases/{caseId}/approvals")
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasRole('APPROVER')")
    public DecisionView decide(@PathVariable String caseId, @Valid @RequestBody DecisionRequest request,
                               @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase item = access.find(caseId, jwt);
        if (item.getCreatedBy().equals(jwt.getSubject())) throw new MakerCheckerConflictException();
        if (decisions.findByCaseIdAndTenantId(caseId, item.getTenantId()).isPresent()) throw new ApprovalConflictException();
        // The approver must have the newest evidence in front of them, or none exists.
        String newest = investigations.findByTenantIdAndCaseIdOrderByCreatedAtDesc(item.getTenantId(), caseId).stream()
                .filter(run -> run.getResult() != null).map(Investigation::getId).findFirst().orElse(null);
        if (newest != null && !newest.equals(request.investigationId())) throw new EvidenceNotSeenException();
        String policyVersion = null;
        if ("APPROVED".equals(request.decision())) {
            if (request.actionType() == null || request.estimatedCost() == null) {
                throw new ApprovalDetailsMissingException();
            }
            PolicyEngine.PolicyResult result =
                    policy.evaluate(item.getTenantId(), request.actionType(), request.estimatedCost());
            if (!result.passed()) throw new PolicyViolationException(result.violations());
            policyVersion = result.version();
        }
        try {
            return DecisionView.from(service.decide(item, new ApprovalDecision("approval-" + UUID.randomUUID(), item,
                    jwt.getSubject(), request.decision(), request.reason(), request.actionType(),
                    request.estimatedCost(), policyVersion, newest, clock.instant())));
        } catch (DataIntegrityViolationException race) {
            throw new ApprovalConflictException(); // another approver was a moment faster
        }
    }

    /** Closes a decided case with what really happened. */
    @PostMapping("/api/v1/cases/{caseId}/outcome")
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER')")
    public OutcomeView close(@PathVariable String caseId, @Valid @RequestBody OutcomeRequest request,
                             @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase item = access.find(caseId, jwt);
        if (item.getStatus() != DisruptionCase.Status.DECIDED) throw new CaseStatusException();
        try {
            return OutcomeView.from(service.close(item, new CaseOutcome(item, request.stockoutHours(),
                    request.delayHours(), request.notes(), jwt.getSubject(), clock.instant())));
        } catch (DataIntegrityViolationException race) {
            throw new CaseStatusException(); // a colleague closed it a moment before
        }
    }

    /** actionType and estimatedCost are required to approve; a rejection may leave them out. */
    public record DecisionRequest(
            @NotBlank @Pattern(regexp = "APPROVED|REJECTED") String decision,
            @NotBlank @Size(max = 1000) String reason,
            @Pattern(regexp = "reroute_inventory|split_shipment|substitute_sku|hold_for_review") String actionType,
            @DecimalMin("0") @Digits(integer = 12, fraction = 2) BigDecimal estimatedCost,
            @Size(max = 80) String investigationId) { }

    public record DecisionView(String id, String caseId, String decision, String reason,
                               String checkerSubject, Instant decidedAt, String actionType,
                               BigDecimal estimatedCost, String policyVersion, String investigationId) {
        static DecisionView from(ApprovalDecision item) {
            return new DecisionView(item.getId(), item.getCaseId(), item.getDecision(), item.getReason(),
                    item.getCheckerSubject(), item.getDecidedAt(), item.getActionType(), item.getEstimatedCost(),
                    item.getPolicyVersion(), item.getInvestigationId());
        }
    }

    /** Leave stockoutHours out when the stock never ran out. */
    public record OutcomeRequest(
            @DecimalMin("0") @DecimalMax("8760") Double stockoutHours,
            @NotNull @DecimalMin("0") @DecimalMax("8760") Double delayHours,
            @Size(max = 1000) String notes) { }

    public record OutcomeView(Double stockoutHours, double delayHours, String notes, String recordedBy, Instant recordedAt) {
        static OutcomeView from(CaseOutcome item) {
            return new OutcomeView(item.getStockoutHours(), item.getDelayHours(), item.getNotes(), item.getRecordedBy(),
                    item.getRecordedAt());
        }
    }
}
