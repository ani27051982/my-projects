// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.stereotype.Service;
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
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.ScenarioDetail;
import dev.animesh.crewops.ops.domain.ScenarioStatus;
import dev.animesh.crewops.ops.repo.DecisionRepository;
import dev.animesh.crewops.ops.repo.DecisionRepository.DecisionRow;
import dev.animesh.crewops.ops.repo.ScenarioRepository;

/**
 * Scenario life cycle: open one per risk cluster and ask the solver for plans, store the plans,
 * and approve one plan by applying it through roster-service.
 */
@Service
public class ScenarioService {

    private static final Logger log = LoggerFactory.getLogger(ScenarioService.class);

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

    /** risk.items.v1: one scenario per cluster that has no open scenario yet. */
    public List<Scenario> onRiskItems(RiskItemsEvent event) {
        Map<String, List<RiskItem>> byCluster = new LinkedHashMap<>();
        event.items().forEach(i -> byCluster.computeIfAbsent(i.clusterId(), k -> new java.util.ArrayList<>()).add(i));
        return byCluster.entrySet().stream()
                .map(e -> open(e.getKey(),
                        e.getValue().stream().map(RiskItem::crewId).distinct().toList(),
                        e.getValue().stream().map(RiskItem::riskId).distinct().toList(), "risk-engine"))
                .flatMap(Optional::stream)
                .toList();
    }

    /** Manual open from the console; 409 when the cluster already has an open scenario. */
    public Scenario openManually(String clusterId, List<String> crewIds, List<String> riskIds, String actor) {
        if (clusterId == null || clusterId.isBlank() || crewIds == null || crewIds.isEmpty()) {
            throw new BadRequestException("cluster_id and crew_ids are required");
        }
        return open(clusterId, crewIds, riskIds == null ? List.of() : riskIds, actor)
                .orElseThrow(() -> new ConflictException("cluster " + clusterId + " already has an open scenario"));
    }

    private Optional<Scenario> open(String clusterId, List<String> crewIds, List<String> riskIds, String actor) {
        Optional<Scenario> opened = tx.execute(status -> {
            scenarios.lockCluster(clusterId);
            if (scenarios.findOpenByCluster(clusterId).isPresent()) {
                return Optional.<Scenario>empty();
            }
            long version = roster.currentVersion();
            Instant now = clock.instant();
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
            Scenario s = scenarios.find(scenarioId).orElseThrow(() -> new NotFoundException("unknown scenario " + scenarioId));
            if (s.status() == ScenarioStatus.APPLIED) {
                throw new ConflictException("scenario " + scenarioId + " is already applied");
            }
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

    // --- options -----------------------------------------------------------------------------

    /** recovery.options.v1: store the plans and move the scenario on. */
    public void onOptions(RecoveryOptions event) {
        Optional<ScenarioDetail> detail = tx.execute(status -> {
            Optional<Scenario> found = scenarios.find(event.scenarioId());
            if (found.isEmpty() || !found.get().status().open()) {
                log.warn("ignoring recovery.options.v1 for scenario {} ({})", event.scenarioId(),
                        found.map(s -> s.status().name()).orElse("unknown"));
                return Optional.<ScenarioDetail>empty();
            }
            List<RecoveryOption> options = event.options() == null ? List.of() : event.options();
            options.forEach(o -> scenarios.insertOption(event.scenarioId(), o));
            ScenarioStatus next = event.hasPlan() ? ScenarioStatus.OPTIONS_READY : ScenarioStatus.NO_LEGAL_PLAN;
            scenarios.updateStatus(event.scenarioId(), next, clock.instant());
            audit.append("recovery-solver", "OPTIONS_RECEIVED", event.scenarioId(),
                    Map.of("solver_status", event.status(), "options", options.size()));
            return Optional.of(new ScenarioDetail(scenarios.find(event.scenarioId()).orElseThrow(),
                    scenarios.options(event.scenarioId())));
        });
        detail.ifPresent(d -> stream.publish("scenario", d));
    }

    // --- approval ----------------------------------------------------------------------------

    /**
     * Approves an option. Redis SET NX on idem:{key} is the fast path; the unique idempotency_key in
     * ops.decision is the final guard. A repeated key returns the first result.
     */
    public ApprovalResult approve(String scenarioId, String optionId, String idempotencyKey, String user) {
        if (idempotencyKey == null || idempotencyKey.isBlank()) {
            throw new BadRequestException("Idempotency-Key header is required");
        }
        if (optionId == null || optionId.isBlank()) {
            throw new BadRequestException("option_id is required");
        }
        String redisKey = "idem:" + idempotencyKey;
        Boolean first = redis.opsForValue().setIfAbsent(redisKey, "pending", Ttl.withJitter(props.idempotencyTtl()));
        Optional<DecisionRow> earlier = decisions.findByKey(idempotencyKey);
        if (earlier.isPresent()) {
            return replay(earlier.get());
        }
        if (Boolean.FALSE.equals(first)) {
            log.info("idempotency key {} seen in Redis but not stored yet; continuing to the database guard",
                    idempotencyKey);
        }

        Scenario scenario = scenarios.find(scenarioId)
                .orElseThrow(() -> new NotFoundException("unknown scenario " + scenarioId));
        OptionView option = scenarios.findOption(optionId)
                .filter(o -> o.scenarioId().equals(scenarioId))
                .orElseThrow(() -> new NotFoundException("option " + optionId + " is not part of " + scenarioId));
        if (scenario.status() != ScenarioStatus.OPTIONS_READY) {
            throw new ConflictException("scenario " + scenarioId + " is " + scenario.status());
        }

        ApplyResponse response = roster.apply(new RosterGateway.ApplyCommand(optionId, scenarioId,
                scenario.rosterVersion(), user, option.changes()));
        ApprovalResult result = switch (response) {
            case ApplyResponse.Applied a -> result(scenarioId, optionId, DecisionOutcome.APPLIED, a.rosterVersion(), null, null);
            case ApplyResponse.VersionMoved m -> result(scenarioId, optionId, DecisionOutcome.REJECTED_VERSION, null,
                    m.currentVersion(), null);
            case ApplyResponse.GuardFailed g -> result(scenarioId, optionId, DecisionOutcome.REJECTED_GUARD, null, null,
                    g.violations());
        };

        try {
            tx.executeWithoutResult(status -> {
                decisions.insert(new DecisionRow(result.decisionId(), scenarioId, optionId, user, idempotencyKey,
                        result.outcome().name(), EventJson.write(result)));
                if (result.outcome() == DecisionOutcome.APPLIED) {
                    scenarios.updateStatus(scenarioId, ScenarioStatus.APPLIED, clock.instant());
                }
                audit.append(user, "SCENARIO_" + result.outcome().name(), scenarioId,
                        Map.of("option_id", optionId, "decision_id", result.decisionId()));
            });
        } catch (DuplicateKeyException e) {
            return replay(decisions.findByKey(idempotencyKey).orElseThrow());
        }
        redis.opsForValue().set(redisKey, result.decisionId(), Ttl.withJitter(props.idempotencyTtl()));
        stream.publish("scenario", detail(scenarioId));
        return result;
    }

    private static ApprovalResult result(String scenarioId, String optionId, DecisionOutcome outcome, Long rosterVersion,
                                         Long currentVersion, List<RosterViolation> violations) {
        return new ApprovalResult("dec-" + UUID.randomUUID(), scenarioId, optionId, outcome, rosterVersion,
                currentVersion, violations, outcome == DecisionOutcome.REJECTED_VERSION, false);
    }

    private static ApprovalResult replay(DecisionRow row) {
        JsonNode stored = EventJson.mapper().readTree(row.detail());
        return EventJson.mapper().treeToValue(stored, ApprovalResult.class).asReplay();
    }
}
