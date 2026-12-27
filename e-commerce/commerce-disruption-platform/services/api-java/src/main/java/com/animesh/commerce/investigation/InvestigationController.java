// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import com.animesh.commerce.casework.CaseAccess;
import com.animesh.commerce.casework.DisruptionCase;
import com.animesh.commerce.security.Caller;
import jakarta.validation.Valid;
import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotEmpty;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.net.URI;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.MediaType;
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
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

/** Starts investigations and shows them. The work itself runs in the background. */
@RestController
@RequestMapping("/api/v1/cases/{caseId}/investigations")
public class InvestigationController {
    private static final String READERS = "hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER','APPROVER')";
    private final CaseAccess cases;
    private final InvestigationService service;
    private final InvestigationRepository investigations;
    private final ProgressStream progress;
    private final ObjectMapper json;

    public InvestigationController(CaseAccess cases, InvestigationService service,
                                   InvestigationRepository investigations, ProgressStream progress, ObjectMapper json) {
        this.cases = cases;
        this.service = service;
        this.investigations = investigations;
        this.progress = progress;
        this.json = json;
    }

    /** Answers 202 at once. The caller follows the stream, or asks again for the result. */
    @PostMapping
    @PreAuthorize("hasAnyRole('OPS_ANALYST','INCIDENT_COMMANDER')")
    public ResponseEntity<InvestigationView> start(@PathVariable String caseId, @Valid @RequestBody InvestigationInput input,
                                                   @AuthenticationPrincipal Jwt jwt) {
        DisruptionCase item = cases.open(caseId, jwt);
        Map<String, Object> request = new HashMap<>();
        request.put("tenant_id", item.getTenantId());
        request.put("event_id", item.getId());
        request.put("disruption_type", item.getDisruptionType());
        request.put("summary", item.getSummary());
        request.put("affected_skus", input.affectedSkus());
        request.put("region", input.region());
        request.put("signals", input.signals().stream().map(SignalInput::toPayload).toList());
        Investigation started = service.start(item, request, jwt.getSubject());
        return ResponseEntity.accepted()
                .location(URI.create("/api/v1/cases/" + caseId + "/investigations/" + started.getId()))
                .body(view(started, false));
    }

    /** Newest first, without the results. */
    @GetMapping
    @PreAuthorize(READERS)
    public List<InvestigationView> list(@PathVariable String caseId, @AuthenticationPrincipal Jwt jwt) {
        cases.find(caseId, jwt);
        return investigations.findByTenantIdAndCaseIdOrderByCreatedAtDesc(Caller.tenant(jwt), caseId).stream()
                .map(item -> view(item, false)).toList();
    }

    @GetMapping("/{investigationId}")
    @PreAuthorize(READERS)
    public InvestigationView get(@PathVariable String caseId, @PathVariable String investigationId,
                                 @AuthenticationPrincipal Jwt jwt) {
        return view(find(caseId, investigationId, jwt), true);
    }

    @GetMapping(value = "/{investigationId}/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    @PreAuthorize(READERS)
    public SseEmitter stream(@PathVariable String caseId, @PathVariable String investigationId,
                             @RequestHeader(value = "Last-Event-ID", defaultValue = "0") int after,
                             @AuthenticationPrincipal Jwt jwt) {
        return progress.open(find(caseId, investigationId, jwt).getId(), after);
    }

    private Investigation find(String caseId, String investigationId, Jwt jwt) {
        return investigations.findByIdAndCaseIdAndTenantId(investigationId, caseId, Caller.tenant(jwt))
                .orElseThrow(InvestigationNotFoundException::new);
    }

    private InvestigationView view(Investigation item, boolean withResult) {
        JsonNode result = withResult && item.getResult() != null ? json.readTree(item.getResult()) : null;
        return new InvestigationView(item.getId(), item.getCaseId(), item.getStatus().name(), item.getErrorCode(),
                item.getModelCalls(), item.getCreatedAt(), item.getFinishedAt(), result);
    }

    public record InvestigationView(String id, String caseId, String status, String errorCode, int modelCalls,
                                    Instant createdAt, Instant finishedAt, JsonNode result) { }

    public record InvestigationInput(
            @NotEmpty @Size(max = 100) List<@NotBlank @Size(max = 120) String> affectedSkus,
            @NotBlank @Size(max = 100) String region,
            @NotEmpty @Size(max = 200) List<@Valid SignalInput> signals) { }

    public record SignalInput(
            @NotBlank @Pattern(regexp = "order|inventory|warehouse|carrier|supplier") String source,
            @NotBlank @Size(max = 120) String entity_id,
            @NotBlank @Size(max = 2000) String description,
            @NotBlank @Size(min = 10, max = 40) String observed_at,
            @Size(max = 30) Map<String, Object> attributes) {
        /** The agents take text, numbers and yes or no. They would refuse anything else much later. */
        @AssertTrue
        boolean isAttributesPlain() {
            return attributes == null || attributes.values().stream().allMatch(value ->
                    value instanceof String || value instanceof Number || value instanceof Boolean);
        }

        /** The agents expect an object for attributes, so an omitted value becomes empty. */
        Map<String, Object> toPayload() {
            return Map.of("source", source, "entity_id", entity_id, "description", description,
                    "observed_at", observed_at, "attributes", attributes == null ? Map.of() : attributes);
        }
    }

    /** Mapped to 404 INVESTIGATION_NOT_FOUND. */
    public static class InvestigationNotFoundException extends RuntimeException { }
}
