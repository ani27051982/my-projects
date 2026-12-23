// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.casework.ApprovalController.DecisionView;
import com.animesh.commerce.casework.ApprovalController.OutcomeView;
import com.animesh.commerce.events.CaseEventRepository;
import com.animesh.commerce.idempotency.IdempotencyStore;
import com.animesh.commerce.security.Caller;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.data.domain.Limit;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** Case endpoints. The tenant comes only from the signed token. */
@RestController
@RequestMapping("/api/v1/cases")
public class CaseController {
    static final String IDEMPOTENCY_HEADER = "Idempotency-Key";
    static final String REPLAYED_HEADER = "Idempotent-Replayed";
    private static final java.util.regex.Pattern KEY_FORMAT = java.util.regex.Pattern.compile("[A-Za-z0-9._:-]{8,100}");
    private static final String READERS = "hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER','APPROVER')";
    private final DisruptionCaseRepository repository;
    private final CaseAccess access;
    private final CaseService service;
    private final IdempotencyStore idempotency;
    private final CaseEventRepository events;
    private final ApprovalDecisionRepository decisions;
    private final CaseOutcomeRepository outcomes;
    private final Clock clock;

    public CaseController(DisruptionCaseRepository repository, CaseAccess access, CaseService service,
                          IdempotencyStore idempotency, CaseEventRepository events,
                          ApprovalDecisionRepository decisions, CaseOutcomeRepository outcomes, Clock clock) {
        this.repository = repository;
        this.access = access;
        this.service = service;
        this.idempotency = idempotency;
        this.events = events;
        this.decisions = decisions;
        this.outcomes = outcomes;
        this.clock = clock;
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
        String tenant = Caller.tenant(jwt);
        DisruptionCase item = new DisruptionCase("case-" + UUID.randomUUID(), tenant, request.disruptionType(),
                request.summary(), jwt.getSubject(), key, null, clock.instant());
        if (key == null) return created(service.open(item));
        if (!KEY_FORMAT.matcher(key).matches()) throw new InvalidIdempotencyKeyException();
        var earlier = idempotency.find(tenant, key).flatMap(repository::findById)
                .filter(found -> found.getTenantId().equals(tenant))
                .or(() -> repository.findByTenantIdAndIdempotencyKey(tenant, key));
        if (earlier.isPresent()) return replay(earlier.get(), request);
        try {
            DisruptionCase saved = service.open(item);
            idempotency.remember(tenant, key, saved.getId());
            return created(saved);
        } catch (DataIntegrityViolationException race) {
            // Another request with the same key won the insert; return its case.
            return replay(repository.findByTenantIdAndIdempotencyKey(tenant, key).orElseThrow(() -> race), request);
        }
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

    /** Newest first. For the next page, pass the createdAt of the last case as {@code before}. */
    @GetMapping
    @PreAuthorize(READERS)
    public List<CaseView> list(@RequestParam(required = false) Instant before,
                               @RequestParam(defaultValue = "50") @Min(1) @Max(200) int limit,
                               @AuthenticationPrincipal Jwt jwt) {
        Instant end = before == null ? clock.instant().plusSeconds(60) : before;
        return repository.findByTenantIdAndCreatedAtBeforeOrderByCreatedAtDesc(Caller.tenant(jwt), end, Limit.of(limit))
                .stream().map(CaseView::from).toList();
    }

    /** The case with its decision and outcome, once there are any. */
    @GetMapping("/{caseId}")
    @PreAuthorize(READERS)
    public CaseDetail get(@PathVariable String caseId, @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase item = access.find(caseId, jwt);
        return new CaseDetail(item.getId(), item.getDisruptionType(), item.getSummary(), item.getStatus().name(),
                item.getCreatedAt(),
                decisions.findByCaseIdAndTenantId(caseId, item.getTenantId()).map(DecisionView::from).orElse(null),
                outcomes.findById(caseId).map(OutcomeView::from).orElse(null));
    }

    @GetMapping("/{caseId}/events")
    @PreAuthorize(READERS)
    public List<EventView> timeline(@PathVariable String caseId, @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase found = access.find(caseId, jwt);
        return events.findAllByTenantIdAndCaseIdOrderByOccurredAtAsc(found.getTenantId(), caseId).stream()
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

    public record CreateCase(@NotBlank @Pattern(regexp = "supplier_delay|carrier_outage|warehouse_backlog|inventory_shortage") String disruptionType,
                             @NotBlank @Size(max = 4000) String summary) { }

    public record CaseView(String id, String disruptionType, String summary, String status, Instant createdAt) {
        static CaseView from(DisruptionCase item) {
            return new CaseView(item.getId(), item.getDisruptionType(), item.getSummary(), item.getStatus().name(),
                    item.getCreatedAt());
        }
    }

    public record CaseDetail(String id, String disruptionType, String summary, String status, Instant createdAt,
                             DecisionView decision, OutcomeView outcome) { }
}
