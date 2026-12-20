// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import com.animesh.commerce.agent.AgentAnalysisClient;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** Authenticated case endpoints with tenant identity taken only from the validated JWT. */
@RestController
@RequestMapping("/api/v1/cases")
public class CaseController {
    private final DisruptionCaseRepository repository;
    private final AgentAnalysisClient agentClient;

    public CaseController(DisruptionCaseRepository repository, AgentAnalysisClient agentClient) {
        this.repository = repository;
        this.agentClient = agentClient;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER')")
    public CaseView create(@Valid @RequestBody CreateCase request, @AuthenticationPrincipal Jwt jwt) {
        String tenant = tenantId(jwt);
        DisruptionCase saved = repository.save(new DisruptionCase(
                "case-" + UUID.randomUUID(), tenant, request.disruptionType(), request.summary(), jwt.getSubject()));
        return CaseView.from(saved);
    }

    @GetMapping
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER','APPROVER')")
    public List<CaseView> list(@AuthenticationPrincipal Jwt jwt) {
        return repository.findAllByTenantIdOrderByCreatedAtDesc(tenantId(jwt)).stream()
                .map(CaseView::from).toList();
    }

    @GetMapping("/{caseId}")
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER','APPROVER')")
    public CaseView get(@PathVariable String caseId, @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase found = repository.findById(caseId)
                .filter(item -> item.getTenantId().equals(tenantId(jwt)))
                .orElseThrow(() -> new CaseNotFoundException());
        return CaseView.from(found);
    }

    @PostMapping("/{caseId}/investigations")
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER')")
    public Map<String, Object> investigate(@PathVariable String caseId,
                                 @Valid @RequestBody InvestigationInput input,
                                 @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase item = repository.findById(caseId)
                .filter(candidate -> candidate.getTenantId().equals(tenantId(jwt)))
                .orElseThrow(CaseNotFoundException::new);
        Map<String, Object> payload = new HashMap<>();
        payload.put("tenant_id", item.getTenantId());
        payload.put("event_id", item.getId());
        payload.put("disruption_type", item.getDisruptionType());
        payload.put("summary", item.getSummary());
        payload.put("affected_skus", input.affectedSkus());
        payload.put("region", input.region());
        payload.put("signals", input.signals().stream().map(SignalInput::toPayload).toList());
        return agentClient.analyze(payload);
    }

    private String tenantId(Jwt jwt) {
        String value = jwt.getClaimAsString("tenant_id");
        if (value == null || value.isBlank()) throw new TenantScopeMissingException();
        return value;
    }

    public record CreateCase(@NotBlank @Pattern(regexp = "supplier_delay|carrier_outage|warehouse_backlog|inventory_shortage") String disruptionType,
                             @NotBlank @Size(max = 4000) String summary) { }
    public record InvestigationInput(
            @NotEmpty @Size(max = 100) List<@NotBlank @Size(max = 120) String> affectedSkus,
            @NotBlank @Size(max = 100) String region,
            @NotEmpty @Size(max = 200) List<@Valid SignalInput> signals) { }
    public record SignalInput(
            @NotBlank @Pattern(regexp = "order|inventory|warehouse|carrier|supplier") String source,
            @NotBlank @Size(max = 120) String entity_id,
            @NotBlank @Size(max = 2000) String description,
            @NotBlank @Size(min = 10, max = 40) String observed_at,
            Map<String, Object> attributes) {
        /** The agent contract expects an object for attributes, so an omitted value becomes empty. */
        Map<String, Object> toPayload() {
            Map<String, Object> signal = new HashMap<>();
            signal.put("source", source);
            signal.put("entity_id", entity_id);
            signal.put("description", description);
            signal.put("observed_at", observed_at);
            signal.put("attributes", attributes == null ? Map.of() : attributes);
            return signal;
        }
    }
    public record CaseView(String id, String disruptionType, String summary, String status,
                           Instant createdAt) {
        static CaseView from(DisruptionCase item) {
            return new CaseView(item.getId(), item.getDisruptionType(), item.getSummary(),
                    item.getStatus(), item.getCreatedAt());
        }
    }
}
