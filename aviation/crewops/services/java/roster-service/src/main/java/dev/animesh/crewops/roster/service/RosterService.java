// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import java.time.Clock;
import java.util.List;
import java.util.Set;

import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RosterChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.roster.domain.ApplyRequest;
import dev.animesh.crewops.roster.domain.ApplyResult;
import dev.animesh.crewops.roster.domain.RosterChange;
import dev.animesh.crewops.roster.repo.RosterRepository;

/**
 * Applies a recovery option in one transaction: lock the roster version, check it, plan the change,
 * run the guard, write the assignment changes, bump the version, record the option and queue
 * roster.changed.v1 in the outbox. Re-applying an option id returns the original result.
 */
@Service
public class RosterService {

    private record Outcome(ApplyResult result, List<String> crews) {
    }

    private final RosterRepository repo;
    private final RosterPlanner planner;
    private final DutyTotals dutyTotals;
    private final TransactionTemplate tx;
    private final TransactionTemplate readOnlyTx;
    private final MeterRegistry meters;
    private final Clock clock;

    public RosterService(RosterRepository repo, RosterPlanner planner, DutyTotals dutyTotals,
                         TransactionTemplate tx, MeterRegistry meters, Clock clock) {
        this.repo = repo;
        this.planner = planner;
        this.dutyTotals = dutyTotals;
        this.tx = tx;
        this.readOnlyTx = new TransactionTemplate(tx.getTransactionManager());
        this.readOnlyTx.setReadOnly(true);
        this.meters = meters;
        this.clock = clock;
    }

    public long currentVersion() {
        return repo.currentVersion();
    }

    public ApplyResult apply(ApplyRequest request) {
        List<RosterChange> changes = request.rosterChanges();
        Outcome outcome = tx.execute(status -> applyInTransaction(request, changes));
        dutyTotals.refreshQuietly(outcome.crews());
        count("apply", outcome.result());
        return outcome.result();
    }

    public ApplyResult check(ApplyRequest request) {
        List<RosterChange> changes = request.rosterChanges();
        ApplyResult result = readOnlyTx.execute(status -> {
            long version = repo.currentVersion();
            if (version != request.expectedVersion()) {
                return new ApplyResult.VersionConflict(version);
            }
            RosterPlanner.Plan plan = planner.plan(changes);
            return plan.legal() ? new ApplyResult.Applied(version) : new ApplyResult.GuardRejected(plan.violations());
        });
        count("check", result);
        return result;
    }

    private Outcome applyInTransaction(ApplyRequest request, List<RosterChange> changes) {
        long version = repo.lockVersion();
        var previous = repo.appliedVersion(request.optionId());
        if (previous.isPresent()) {
            return new Outcome(new ApplyResult.Applied(previous.get()), List.of());
        }
        if (version != request.expectedVersion()) {
            return new Outcome(new ApplyResult.VersionConflict(version), List.of());
        }
        RosterPlanner.Plan plan = planner.plan(changes);
        if (!plan.legal()) {
            return new Outcome(new ApplyResult.GuardRejected(plan.violations()), List.of());
        }
        long next = version + 1;
        plan.after().forEach((crew, after) -> {
            Set<String> before = plan.before().get(crew);
            before.stream().filter(p -> !after.contains(p)).sorted().forEach(p -> repo.closeAssignment(crew, p));
            after.stream().filter(p -> !before.contains(p)).sorted().forEach(p -> repo.insertAssignment(crew, p, next));
        });
        plan.overlay().addedDeadheads().forEach((pairing, legs) -> legs.forEach(l -> repo.addPairingLeg(pairing, l, true)));
        plan.overlay().cancelled().forEach((pairing, legs) -> legs.forEach(l -> repo.cancelPairingLeg(pairing, l)));
        repo.setVersion(next);
        repo.insertAppliedOption(request.optionId(), next);

        RosterChanged event = new RosterChanged(EventJson.newEventId(), clock.instant(), request.optionId(),
                blankToNull(request.scenarioId()), next, plan.crewIds(), request.changes(),
                blankToNull(request.approvedBy()));
        String key = plan.crewIds().isEmpty() ? request.optionId() : plan.crewIds().getFirst();
        repo.insertOutbox(Topics.ROSTER_CHANGED, key, EventJson.write(event));
        return new Outcome(new ApplyResult.Applied(next), plan.crewIds());
    }

    private void count(String operation, ApplyResult result) {
        String outcome = switch (result) {
            case ApplyResult.Applied a -> "applied";
            case ApplyResult.VersionConflict c -> "version_conflict";
            case ApplyResult.GuardRejected g -> "guard_rejected";
        };
        meters.counter("crewops.roster." + operation, "outcome", outcome).increment();
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }
}
