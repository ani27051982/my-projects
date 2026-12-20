// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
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

/** Human decision endpoint with tenant check, distinct approver, and immutable outcome. */
@RestController
public class ApprovalController {
    private final DisruptionCaseRepository cases;
    private final ApprovalDecisionRepository decisions;

    public ApprovalController(DisruptionCaseRepository cases, ApprovalDecisionRepository decisions) {
        this.cases = cases;
        this.decisions = decisions;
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
        ApprovalDecision decision = decisions.save(new ApprovalDecision(
                "approval-" + UUID.randomUUID(), caseId, tenant, item.getCreatedBy(), jwt.getSubject(),
                request.decision(), request.reason()));
        return DecisionView.from(decision);
    }

    public record DecisionRequest(@NotBlank @Pattern(regexp = "APPROVED|REJECTED") String decision,
                                  @NotBlank @Size(max = 1000) String reason) { }
    public record DecisionView(String id, String caseId, String decision, String reason,
                               String checkerSubject, Instant decidedAt) {
        static DecisionView from(ApprovalDecision item) {
            return new DecisionView(item.getId(), item.getCaseId(), item.getDecision(), item.getReason(),
                    item.getCheckerSubject(), item.getDecidedAt());
        }
    }
}
