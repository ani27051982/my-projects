// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.api;

import java.util.List;
import java.util.Map;

import jakarta.validation.Valid;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.request.WebRequest;

import dev.animesh.crewops.roster.domain.ApplyRequest;
import dev.animesh.crewops.roster.domain.ApplyResult;
import dev.animesh.crewops.roster.domain.CrewViolation;
import dev.animesh.crewops.roster.domain.DutyTotalsView;
import dev.animesh.crewops.roster.domain.InvalidChangeException;
import dev.animesh.crewops.roster.service.DutyTotals;
import dev.animesh.crewops.roster.service.RosterService;

/** The internal roster API described in contracts/roster-api.md. */
@RestController
public class RosterController {

    public record AppliedBody(boolean applied, long rosterVersion) {
    }

    public record CheckedBody(boolean applied, boolean legal, long rosterVersion) {
    }

    public record ConflictBody(boolean applied, long currentVersion) {
    }

    public record RejectedBody(boolean applied, List<CrewViolation> violations) {
    }

    private final RosterService roster;
    private final DutyTotals dutyTotals;

    public RosterController(RosterService roster, DutyTotals dutyTotals) {
        this.roster = roster;
        this.dutyTotals = dutyTotals;
    }

    /**
     * The option id is the idempotency key of an apply: a repeated option id returns the first result.
     * An Idempotency-Key header (draft 09) is accepted and must then be that option id.
     */
    @PostMapping("/rosters/apply")
    public ResponseEntity<?> apply(@Valid @RequestBody ApplyRequest request,
                                   @RequestHeader(name = "Idempotency-Key", required = false) String idempotencyKey) {
        if (idempotencyKey != null && !idempotencyKey.equals(request.optionId())) {
            throw new InvalidChangeException("Idempotency-Key must be the option_id of the change");
        }
        return switch (roster.apply(request)) {
            case ApplyResult.Applied a -> ResponseEntity.ok(new AppliedBody(true, a.rosterVersion()));
            case ApplyResult.VersionConflict c -> conflict(c);
            case ApplyResult.GuardRejected g -> rejected(g);
        };
    }

    @PostMapping("/rosters/check")
    public ResponseEntity<?> check(@Valid @RequestBody ApplyRequest request) {
        return switch (roster.check(request)) {
            case ApplyResult.Applied a -> ResponseEntity.ok(new CheckedBody(false, true, a.rosterVersion()));
            case ApplyResult.VersionConflict c -> conflict(c);
            case ApplyResult.GuardRejected g -> rejected(g);
        };
    }

    @GetMapping("/rosters/version")
    public ResponseEntity<Map<String, Long>> version(WebRequest request) {
        long version = roster.currentVersion();
        String etag = "\"" + version + "\"";
        if (request.checkNotModified(etag)) {
            return null;
        }
        return ResponseEntity.ok().eTag(etag).body(Map.of("version", version));
    }

    @GetMapping("/crews/{crewId}/duty")
    public DutyTotalsView duty(@PathVariable String crewId) {
        return dutyTotals.get(crewId);
    }

    private static ResponseEntity<?> conflict(ApplyResult.VersionConflict c) {
        return ResponseEntity.status(HttpStatus.CONFLICT).body(new ConflictBody(false, c.currentVersion()));
    }

    private static ResponseEntity<?> rejected(ApplyResult.GuardRejected g) {
        return ResponseEntity.status(422).body(new RejectedBody(false, g.violations()));
    }
}
