// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import java.util.List;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import dev.animesh.crewops.ops.domain.ApprovalResult;
import dev.animesh.crewops.ops.domain.RejectionResult;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.ScenarioDetail;
import dev.animesh.crewops.ops.service.ScenarioService;
import dev.animesh.crewops.ops.service.ScenarioStream;

@RestController
@RequestMapping("/api/v1")
public class ScenarioController {

    public record OpenScenarioRequest(String clusterId, List<String> crewIds, List<String> riskIds) {
    }

    public record ApproveRequest(String optionId) {
    }

    public record RejectRequest(String reason) {
    }

    private final ScenarioService scenarios;
    private final ScenarioStream stream;

    public ScenarioController(ScenarioService scenarios, ScenarioStream stream) {
        this.scenarios = scenarios;
        this.stream = stream;
    }

    @GetMapping("/scenarios")
    public List<Scenario> list(@RequestParam(defaultValue = "50") int limit) {
        return scenarios.list(Math.clamp(limit, 1, 500));
    }

    @GetMapping("/scenarios/{id}")
    public ScenarioDetail get(@PathVariable String id) {
        return scenarios.detail(id);
    }

    @PostMapping("/scenarios")
    public ResponseEntity<Scenario> open(@RequestBody OpenScenarioRequest body, Authentication auth) {
        Scenario s = scenarios.openManually(body.clusterId(), body.crewIds(), body.riskIds(), auth.getName());
        return ResponseEntity.status(HttpStatus.CREATED).body(s);
    }

    @PostMapping("/scenarios/{id}/approve")
    public ResponseEntity<ApprovalResult> approve(@PathVariable String id, @RequestBody ApproveRequest body,
                                                  @RequestHeader("Idempotency-Key") String idempotencyKey,
                                                  Authentication auth) {
        ApprovalResult result = scenarios.approve(id, body.optionId(), idempotencyKey, auth.getName());
        return ResponseEntity.status(result.outcome().httpStatus()).body(result);
    }

    /** Rejects every plan of the scenario with a reason; Idempotency-Key is optional (draft 09). */
    @PostMapping("/scenarios/{id}/reject")
    public RejectionResult reject(@PathVariable String id, @RequestBody RejectRequest body,
                                  @RequestHeader(name = "Idempotency-Key", required = false) String idempotencyKey,
                                  Authentication auth) {
        return scenarios.reject(id, body.reason(), idempotencyKey, auth.getName());
    }

    @PostMapping("/scenarios/{id}/resolve")
    public Scenario resolve(@PathVariable String id, Authentication auth) {
        return scenarios.resolve(id, auth.getName());
    }

    @GetMapping(path = "/stream", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public SseEmitter stream() {
        return stream.subscribe();
    }
}
