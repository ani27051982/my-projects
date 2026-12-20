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
import com.animesh.commerce.events.CaseEventRepository;
import com.animesh.commerce.idempotency.IdempotencyStore;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** Authenticated case endpoints with tenant identity taken only from the validated JWT. */
@RestController
@RequestMapping("/api/v1/cases")
public class CaseController {
    static final String IDEMPOTENCY_HEADER = "Idempotency-Key";
    static final String REPLAYED_HEADER = "Idempotent-Replayed";
    private static final java.util.regex.Pattern KEY_FORMAT = java.util.regex.Pattern.compile("[A-Za-z0-9._:-]{8,100}");

    private final DisruptionCaseRepository repository;
    private final AgentAnalysisClient agentClient;
    private final IdempotencyStore idempotency;
    private final CaseEventRepository events;

    public CaseController(DisruptionCaseRepository repository, AgentAnalysisClient agentClient,
                          IdempotencyStore idempotency, CaseEventRepository events) {
        this.repository = repository;
        this.agentClient = agentClient;
        this.idempotency = idempotency;
        this.events = events;
    }

    /**
     * Creates a case. With an Idempotency-Key, a repeated request returns the case it created the first
     * time (200 with Idempotent-Replayed: true) instead of creating a second one.
     */
    @PostMapping
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER')")
    public ResponseEntity<CaseView> create(@Valid @RequestBody CreateCase request,
                                           @RequestHeader(value = IDEMPOTENCY_HEADER, required = false) String key,
                                           @AuthenticationPrincipal Jwt jwt) {
        String tenant = tenantId(jwt);
        if (key == null) {
            return created(repository.save(new DisruptionCase(
                    "case-" + UUID.randomUUID(), tenant, request.disruptionType(), request.summary(), jwt.getSubject())));
        }
        if (!KEY_FORMAT.matcher(key).matches()) throw new InvalidIdempotencyKeyException();
        var earlier = idempotency.find(tenant, key).flatMap(repository::findById)
                .filter(item -> item.getTenantId().equals(tenant))
                .or(() -> repository.findByTenantIdAndIdempotencyKey(tenant, key));
        if (earlier.isPresent()) return replay(earlier.get(), request);
        DisruptionCase saved;
        try {
            saved = repository.saveAndFlush(new DisruptionCase("case-" + UUID.randomUUID(), tenant,
                    request.disruptionType(), request.summary(), jwt.getSubject(), key, null));
        } catch (DataIntegrityViolationException race) {
            // Another request with the same key won the insert; return its case.
            return replay(repository.findByTenantIdAndIdempotencyKey(tenant, key)
                    .orElseThrow(() -> race), request);
        }
        idempotency.remember(tenant, key, saved.getId());
        return created(saved);
    }

    private static ResponseEntity<CaseView> created(DisruptionCase item) {
        return ResponseEntity.status(HttpStatus.CREATED).body(CaseView.from(item));
    }

    private static ResponseEntity<CaseView> replay(DisruptionCase item, CreateCase request) {
        if (!item.getDisruptionType().equals(request.disruptionType()) || !item.getSummary().equals(request.summary())) {
            throw new IdempotencyKeyReusedException();
        }
        return ResponseEntity.ok().header(REPLAYED_HEADER, "true").body(CaseView.from(item));
    }

    @GetMapping("/{caseId}/events")
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER','APPROVER')")
    public List<EventView> timeline(@PathVariable String caseId, @AuthenticationPrincipal Jwt jwt) {
        String tenant = tenantId(jwt);
        repository.findById(caseId).filter(item -> item.getTenantId().equals(tenant))
                .orElseThrow(CaseNotFoundException::new);
        return events.findAllByTenantIdAndCaseIdOrderByOccurredAtAsc(tenant, caseId).stream()
                .map(item -> new EventView(item.getEventId(), item.getEventType(), item.getSource(), item.getEntityId(),
                        item.getSummary(), item.getOccurredAt(), item.getReceivedAt(), item.getTriageUrgency(),
                        item.getTriageCategory(), item.getTriageCategoryMatches(), item.getAnomalyScore(),
                        item.getAnomalous()))
                .toList();
    }

    /** Timeline entry; the triage and anomaly fields are advisory and null when the event was not assessed. */
    public record EventView(String eventId, String eventType, String source, String entityId, String summary,
                            Instant occurredAt, Instant receivedAt, String urgency, String triageCategory,
                            Boolean triageCategoryMatches, Double anomalyScore, Boolean anomalous) { }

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
