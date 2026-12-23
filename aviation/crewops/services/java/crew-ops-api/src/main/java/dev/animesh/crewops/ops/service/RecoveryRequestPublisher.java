// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.time.Duration;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryRequested;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.ops.domain.Scenario;

/**
 * Builds recovery.requested.v1 (keyed by cluster id) and rules.changed.v1 (keyed by rule set id).
 * In the running service the sink is the transactional outbox (OutboxEventSink), so an event is
 * stored with the scenario or approval it belongs to and published by OpsOutboxRelay after commit.
 * The KafkaTemplate constructor sends straight to Kafka and is kept for tools and tests.
 */
@Component
public class RecoveryRequestPublisher {

    private final EventSink sink;
    private final Clock clock;

    @Autowired
    public RecoveryRequestPublisher(EventSink sink, Clock clock) {
        this.sink = sink;
        this.clock = clock;
    }

    public RecoveryRequestPublisher(KafkaTemplate<String, String> kafka, Clock clock) {
        this(new KafkaEventSink(kafka, Duration.ofSeconds(10)), clock);
    }

    public RecoveryRequested requestPlans(Scenario s, int deadlineSeconds) {
        RecoveryRequested event = new RecoveryRequested(EventJson.newEventId(), clock.instant(), s.scenarioId(),
                s.clusterId(), s.riskIds(), s.crewIds(), deadlineSeconds, s.rosterVersion());
        sink.send(Topics.RECOVERY_REQUESTED, s.clusterId(), EventJson.write(event));
        return event;
    }

    public RulesChanged rulesChanged(String ruleSetId, int version, String approvedBy) {
        RulesChanged event = new RulesChanged(EventJson.newEventId(), clock.instant(), ruleSetId, version, approvedBy);
        sink.send(Topics.RULES_CHANGED, ruleSetId, EventJson.write(event));
        return event;
    }
}
