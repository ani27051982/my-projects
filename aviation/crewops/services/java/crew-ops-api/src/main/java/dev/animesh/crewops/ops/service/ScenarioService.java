// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.stream.Stream;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryOption;
import dev.animesh.crewops.common.events.RecoveryOptions;
import dev.animesh.crewops.common.events.RiskItem;
import dev.animesh.crewops.common.events.RiskItemsEvent;
import dev.animesh.crewops.common.util.Ttl;
import dev.animesh.crewops.ops.client.RosterGateway;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyResponse;
import dev.animesh.crewops.ops.config.OpsProperties;
import dev.animesh.crewops.ops.domain.ApprovalResult;
import dev.animesh.crewops.ops.domain.BadRequestException;
import dev.animesh.crewops.ops.domain.ConflictException;
import dev.animesh.crewops.ops.domain.DecisionOutcome;
import dev.animesh.crewops.ops.domain.NotFoundException;
import dev.animesh.crewops.ops.domain.OptionView;
import dev.animesh.crewops.ops.domain.RejectionResult;
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.ScenarioDetail;
import dev.animesh.crewops.ops.domain.ScenarioStatus;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.repo.DecisionRepository;
import dev.animesh.crewops.ops.repo.DecisionRepository.DecisionRow;
import dev.animesh.crewops.ops.repo.ScenarioRepository;

/**
 * Scenario life cycle: open one per risk cluster and ask the solver for plans, store the plans,
 * and approve one plan by applying it through roster-service. A scenario the solver never answers
 * expires, so its cluster can be opened again.
 */
@Service
public class ScenarioService {

    private static final Logger log = LoggerFactory.getLogger(ScenarioService.class);
    static final int MAX_REASON = 500;

    private final ScenarioRepository scenarios;
    private final DecisionRepository decisions;
    private final RosterGateway roster;
    private final RecoveryRequestPublisher publisher;
    private final AuditLog audit;
    private final ScenarioStream stream;
    private final StringRedisTemplate redis;
    private final TransactionTemplate tx;
    private final OpsProperties props;
    private final Clock clock;

    public ScenarioService(ScenarioRepository scenarios, DecisionRepository decisions, RosterGateway roster,
                           RecoveryRequestPublisher publisher, AuditLog audit, ScenarioStream stream,
                           StringRedisTemplate redis, TransactionTemplate tx, OpsProperties props, Clock clock) {
        this.scenarios = scenarios;
        this.decisions = decisions;
        this.roster = roster;
        this.publisher = publisher;
        this.audit = audit;
        this.stream = stream;
        this.redis = redis;
        this.tx = tx;
        this.props = props;
        this.clock = clock;
    }

    // --- reads -------------------------------------------------------------------------------

    public List<Scenario> list(int limit) {
        return scenarios.list(limit);
    }

    public ScenarioDetail detail(String scenarioId) {
        Scenario s = scenarios.find(scenarioId).orElseThrow(() -> new NotFoundException("unknown scenario " + scenarioId));
        return new ScenarioDetail(s, scenarios.options(scenarioId));
    }

    // --- opening -----------------------------------------------------------------------------

    /**
     * risk.items.v1: one scenario per cluster that has no open scenario yet. A cluster that was rejected or has
     * no legal plan comes back only when the roster or its crews changed, or after the quiet period; the
     * controller can still ask for plans from the risk board at any time.
     */
    public List<Scenario> onRiskItems(RiskItemsEvent event) {
        Map<String, List<RiskItem>> byCluster = new LinkedHashMap<>();
        event.items().forEach(i -> byCluster.computeIfAbsent(i.clusterId(), k -> new java.util.ArrayList<>()).add(i));
        return byCluster.entrySet().stream()
                .map(e -> open(e.getKey(),
                        e.getValue().stream().map(RiskItem::crewId).distinct().toList(),
                        e.getValue().stream().map(RiskItem::riskId).distinct().toList(), "risk-engine", true))
                .flatMap(Optional::stream)
                .toList();
    }

    /** Manual open from the console; 409 when the cluster already has an open scenario. */
    public Scenario openManually(String clusterId, List<String> crewIds, List<String> riskIds, String actor) {
        if (clusterId == null || clusterId.isBlank() || crewIds == null || crewIds.isEmpty()) {
            throw new BadRequestException("cluster_id and crew_ids are required");
        }
        return open(clusterId, crewIds, riskIds == null ? List.of() : riskIds, actor, false)
                .orElseThrow(() -> new ConflictException("cluster " + clusterId + " already has an open scenario"));
    }

    private Optional<Scenario> open(String clusterId, List<String> crewIds, List<String> riskIds, String actor,
                                    boolean quietly) {
        Optional<Scenario> opened = tx.execute(status -> {
            scenarios.lockCluster(clusterId);
            if (scenarios.findOpenByCluster(clusterId).isPresent()) {
                return Optional.<Scenario>empty();
            }
            long version = roster.currentVersion();
            Instant now = clock.instant();
            if (quietly && scenarios.settledSince(clusterId, version, crewIds, now.minus(props.quietPeriod()))) {
                return Optional.<Scenario>empty();
            }
            Scenario s = new Scenario("sc-" + UUID.randomUUID(), clusterId, List.copyOf(riskIds), List.copyOf(crewIds),
                    ScenarioStatus.REQUESTED, now.plus(props.scenarioDeadline()), now, now, version);
            scenarios.insert(s);
            publisher.requestPlans(s, deadlineSeconds());
            audit.append(actor, "SCENARIO_OPENED", s.scenarioId(),
                    Map.of("cluster_id", clusterId, "crew_ids", crewIds, "roster_version", version));
            return Optional.of(s);
        });
        opened.ifPresent(s -> stream.publish("scenario", s));
        return opened;
    }

    /** Re-solve after the roster moved: request plans again against the current roster version. */
    public Scenario resolve(String scenarioId, String actor) {
        Scenario updated = tx.execute(status -> {
            Scenario s = locked(scenarioId);
            if (s.status() == ScenarioStatus.APPLIED) {
                throw new ConflictException("scenario " + scenarioId + " is already applied");
            }
            refuseWhileApplying(s);
            long version = roster.currentVersion();
            Instant now = clock.instant();
            scenarios.requestAgain(scenarioId, version, now.plus(props.scenarioDeadline()), now);
            Scenario again = scenarios.find(scenarioId).orElseThrow();
            publisher.requestPlans(again, deadlineSeconds());
            audit.append(actor, "SCENARIO_RESOLVE_REQUESTED", scenarioId, Map.of("roster_version", version));
            return again;
        });
        stream.publish("scenario", updated);
        return updated;
    }

    private int deadlineSeconds() {
        return (int) Math.clamp(props.scenarioDeadline().toSeconds(), 1, 600);
    }

    /** Timer: gives up on requests the solver never answered and opens approvals again that were cut off halfway. */
    @Scheduled(fixedDelayString = "${crewops.ops.sweep-ms:15000}")
    public void sweep() {
        try {
            Instant now = clock.instant();
            List<String> changed = tx.execute(status -> {
                List<String> expired = scenarios.expireRequested(now.minus(props.solveGrace()), now);
                expired.forEach(id -> audit.append("crew-ops-api", "SCENARIO_EXPIRED", id, Map.of("reason", "no answer from the solver")));
                List<String> reopened = scenarios.reopenApplying(now.minus(props.applyGrace()), now);
                reopened.forEach(id -> audit.append("crew-ops-api", "SCENARIO_REOPENED", id, Map.of("reason", "approval cut off")));
                return Stream.concat(expired.stream(), reopened.stream()).toList();
            });
            changed.forEach(id -> stream.publish("scenario", detail(id)));
        } catch (DataAccessException | TransactionException e) {
            log.warn("scenario sweep paused, database unavailable: {}", e.getMessage());
        }
    }

    // --- options -----------------------------------------------------------------------------

    /**
     * recovery.options.v1: the plans take the place of the earlier ones and the scenario moves on. An answer made
     * for another roster version than the scenario's comes from before a re-solve and is ignored. An answer without a
     * plan for lack of time or data ends as EXPIRED: it can be asked again, by a person or by the next risk run.
     */
    public void onOptions(RecoveryOptions event) {
        Optional<ScenarioDetail> detail = tx.execute(status -> {
            Optional<Scenario> found = scenarios.findForUpdate(event.scenarioId());
            if (found.isEmpty() || !found.get().status().awaitsPlans()
                    || !Objects.equals(event.rosterVersion(), found.get().rosterVersion())) {
                log.warn("ignoring recovery.options.v1 for scenario {} at roster version {} ({})", event.scenarioId(),
                        event.rosterVersion(), found.map(s -> s.status() + " at " + s.rosterVersion()).orElse("unknown"));
                return Optional.<ScenarioDetail>empty();
            }
            List<RecoveryOption> options = event.options() == null ? List.of() : event.options();
            scenarios.replaceOptions(event.scenarioId(), options);
            ScenarioStatus next = event.hasPlan() ? ScenarioStatus.OPTIONS_READY
                    : event.undecided() ? ScenarioStatus.EXPIRED : ScenarioStatus.NO_LEGAL_PLAN;
            scenarios.updateStatus(event.scenarioId(), next, clock.instant());
            audit.append("recovery-solver", "OPTIONS_RECEIVED", event.scenarioId(),
                    Map.of("solver_status", event.status(), "options", options.size(),
                            "binding_rules", event.bindingRules() == null ? List.of() : event.bindingRules()));
            return Optional.of(new ScenarioDetail(scenarios.find(event.scenarioId()).orElseThrow(),
                    scenarios.options(event.scenarioId())));
        });
        detail.ifPresent(d -> stream.publish("scenario", d));
    }

    // --- approval ----------------------------------------------------------------------------

    /**
     * Approves an option. Redis SET NX on idem:{key} is the fast path; the unique idempotency_key in
     * ops.decision is the final guard, so approvals keep working while Redis is down. A repeated key
     * returns the first result; a key already used for another request is a 422 (Idempotency-Key
     * draft 09). While roster-service applies the plan the scenario is APPLYING and takes no other decision.
     * When no answer comes it is OPTIONS_READY again; approving the same plan once more is safe, because
     * roster-service returns the first result for a repeated option id.
     */
    public ApprovalResult approve(String scenarioId, String optionId, String idempotencyKey, String user) {
        if (idempotencyKey == null || idempotencyKey.isBlank()) {
            throw new BadRequestException("Idempotency-Key header is required");
        }
        if (optionId == null || optionId.isBlank()) {
            throw new BadRequestException("option_id is required");
        }
        String redisKey = "idem:" + idempotencyKey;
        Boolean first = markPending(redisKey);
        Optional<DecisionRow> earlier = decisions.findByKey(idempotencyKey);
        if (earlier.isPresent()) {
            return replayApproval(earlier.get(), scenarioId, optionId);
        }
        if (Boolean.FALSE.equals(first)) {
            log.info("idempotency key {} seen in Redis but not stored yet; continuing to the database guard",
                    idempotencyKey);
        }

        RosterGateway.ApplyCommand command = tx.execute(status -> startApplying(scenarioId, optionId, user));
        ApplyResponse response;
        try {
            response = roster.apply(command);
        } catch (RuntimeException e) {
            scenarios.updateStatus(scenarioId, ScenarioStatus.OPTIONS_READY, clock.instant());
            throw e;
        }
        ApprovalResult result = switch (response) {
            case ApplyResponse.Applied a -> result(scenarioId, optionId, DecisionOutcome.APPLIED, a.rosterVersion(),
                    null, null, null);
            case ApplyResponse.VersionMoved m -> result(scenarioId, optionId, DecisionOutcome.REJECTED_VERSION, null,
                    m.currentVersion(), null, null);
            case ApplyResponse.InvalidPlan i -> result(scenarioId, optionId, DecisionOutcome.INVALID_PLAN, null, null,
                    null, i.reason());
            case ApplyResponse.GuardFailed g -> result(scenarioId, optionId, DecisionOutcome.REJECTED_GUARD, null, null,
                    g.violations(), null);
        };
        ScenarioStatus next = result.outcome() == DecisionOutcome.APPLIED ? ScenarioStatus.APPLIED
                : ScenarioStatus.OPTIONS_READY;

        try {
            tx.executeWithoutResult(status -> {
                decisions.insert(new DecisionRow(result.decisionId(), scenarioId, optionId, user, idempotencyKey,
                        result.outcome().name(), EventJson.write(result)));
                scenarios.updateStatus(scenarioId, next, clock.instant());
                audit.append(user, "SCENARIO_" + result.outcome().name(), scenarioId,
                        Map.of("option_id", optionId, "decision_id", result.decisionId()));
            });
        } catch (DuplicateKeyException e) {
            scenarios.updateStatus(scenarioId, next, clock.instant());
            return replayApproval(decisions.findByKey(idempotencyKey).orElseThrow(), scenarioId, optionId);
        }
        remember(redisKey, result.decisionId());
        log.atInfo().addKeyValue("scenario_id", scenarioId).addKeyValue("decision_id", result.decisionId())
                .addKeyValue("outcome", result.outcome()).log("scenario decision recorded");
        stream.publish("scenario", detail(scenarioId));
        return result;
    }

    /** Checks the request and takes the scenario to APPLYING, in one transaction. */
    private RosterGateway.ApplyCommand startApplying(String scenarioId, String optionId, String user) {
        Scenario scenario = locked(scenarioId);
        OptionView option = scenarios.findOption(optionId)
                .filter(o -> o.scenarioId().equals(scenarioId))
                .orElseThrow(() -> new NotFoundException("option " + optionId + " is not part of " + scenarioId));
        if (scenario.status() != ScenarioStatus.OPTIONS_READY) {
            throw new ConflictException("scenario " + scenarioId + " is " + scenario.status());
        }
        scenarios.updateStatus(scenarioId, ScenarioStatus.APPLYING, clock.instant());
        return new RosterGateway.ApplyCommand(optionId, scenarioId, scenario.rosterVersion(), user, option.changes());
    }

    /** The scenario with its row locked until the transaction ends. */
    private Scenario locked(String scenarioId) {
        return scenarios.findForUpdate(scenarioId)
                .orElseThrow(() -> new NotFoundException("unknown scenario " + scenarioId));
    }

    private static void refuseWhileApplying(Scenario s) {
        if (s.status() == ScenarioStatus.APPLYING) {
            throw new ConflictException("a plan of scenario " + s.scenarioId() + " is being applied right now");
        }
    }

    /**
     * Rejects every plan of a scenario: records a REJECTED decision with the reason, moves the scenario
     * to REJECTED and appends SCENARIO_REJECTED to the audit chain, all in one transaction. No roster
     * change is made. The Idempotency-Key is optional here (the console does not send one); with a key a
     * repeat returns the first answer, without one a repeat finds the scenario decided (409).
     */
    public RejectionResult reject(String scenarioId, String reason, String idempotencyKey, String user) {
        String why = reason == null ? "" : reason.strip();
        if (why.isEmpty()) {
            throw new BadRequestException("reason is required");
        }
        if (why.length() > MAX_REASON) {
            throw new BadRequestException("reason is longer than " + MAX_REASON + " characters");
        }
        boolean keyed = idempotencyKey != null && !idempotencyKey.isBlank();
        String key = keyed ? idempotencyKey : "reject-" + UUID.randomUUID();
        if (keyed) {
            Optional<DecisionRow> earlier = decisions.findByKey(key);
            if (earlier.isPresent()) {
                return replayRejection(earlier.get(), scenarioId, why);
            }
        }
        String decisionId = "dec-" + UUID.randomUUID();
        Scenario rejected;
        try {
            rejected = tx.execute(status -> {
                Scenario s = locked(scenarioId);
                refuseWhileApplying(s);
                if (s.status() == ScenarioStatus.APPLIED || s.status() == ScenarioStatus.REJECTED) {
                    throw new ConflictException("scenario " + scenarioId + " is already decided (" + s.status() + ")");
                }
                decisions.insert(new DecisionRow(decisionId, scenarioId, null, user, key,
                        DecisionOutcome.REJECTED.name(), EventJson.write(Map.of("reason", why)), why));
                scenarios.updateStatus(scenarioId, ScenarioStatus.REJECTED, clock.instant());
                audit.append(user, "SCENARIO_REJECTED", scenarioId, Map.of("decision_id", decisionId, "reason", why));
                return scenarios.find(scenarioId).orElseThrow();
            });
        } catch (DuplicateKeyException e) {
            return replayRejection(decisions.findByKey(key).orElseThrow(), scenarioId, why);
        }
        log.atInfo().addKeyValue("scenario_id", scenarioId).addKeyValue("decision_id", decisionId)
                .addKeyValue("outcome", DecisionOutcome.REJECTED).log("scenario rejected");
        stream.publish("scenario", detail(scenarioId));
        return new RejectionResult(decisionId, scenarioId, rejected.status(), DecisionOutcome.REJECTED, why, user,
                false, rejected);
    }

    private Boolean markPending(String redisKey) {
        try {
            return redis.opsForValue().setIfAbsent(redisKey, "pending", Ttl.withJitter(props.idempotencyTtl()));
        } catch (DataAccessException e) {
            log.warn("Redis unavailable for {}; relying on the database guard: {}", redisKey, e.getMessage());
            return null;
        }
    }

    private void remember(String redisKey, String decisionId) {
        try {
            redis.opsForValue().set(redisKey, decisionId, Ttl.withJitter(props.idempotencyTtl()));
        } catch (DataAccessException e) {
            log.warn("Redis unavailable; {} not cached: {}", redisKey, e.getMessage());
        }
    }

    private ApprovalResult replayApproval(DecisionRow row, String scenarioId, String optionId) {
        if (!row.scenarioId().equals(scenarioId) || !optionId.equals(row.optionId())) {
            throw new UnprocessableException("Idempotency-Key " + row.idempotencyKey()
                    + " was already used for another request");
        }
        return replay(row);
    }

    private RejectionResult replayRejection(DecisionRow row, String scenarioId, String reason) {
        if (!row.scenarioId().equals(scenarioId) || !DecisionOutcome.REJECTED.name().equals(row.outcome())
                || !reason.equals(row.reason())) {
            throw new UnprocessableException("Idempotency-Key " + row.idempotencyKey()
                    + " was already used for another request");
        }
        Scenario s = scenarios.find(scenarioId).orElseThrow();
        return new RejectionResult(row.decisionId(), scenarioId, s.status(), DecisionOutcome.REJECTED, row.reason(),
                row.decidedBy(), true, s);
    }

    private static ApprovalResult result(String scenarioId, String optionId, DecisionOutcome outcome, Long rosterVersion,
                                         Long currentVersion, List<RosterViolation> violations, String reason) {
        boolean resolve = outcome == DecisionOutcome.REJECTED_VERSION || outcome == DecisionOutcome.INVALID_PLAN;
        return new ApprovalResult("dec-" + UUID.randomUUID(), scenarioId, optionId, outcome, rosterVersion,
                currentVersion, violations, reason, resolve, false);
    }

    private static ApprovalResult replay(DecisionRow row) {
        JsonNode stored = EventJson.mapper().readTree(row.detail());
        return EventJson.mapper().treeToValue(stored, ApprovalResult.class).asReplay();
    }
}
