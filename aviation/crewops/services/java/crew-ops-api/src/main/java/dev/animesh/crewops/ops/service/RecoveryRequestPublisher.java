// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Clock;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryRequested;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * Publishes recovery.requested.v1 (keyed by cluster id) and rules.changed.v1 (keyed by rule set id).
 * Sends are synchronous so a failure rolls back the surrounding transaction.
 */
@Component
public class RecoveryRequestPublisher {

    private final KafkaTemplate<String, String> kafka;
    private final Clock clock;

    public RecoveryRequestPublisher(KafkaTemplate<String, String> kafka, Clock clock) {
        this.kafka = kafka;
        this.clock = clock;
    }

    public RecoveryRequested requestPlans(Scenario s, int deadlineSeconds) {
        RecoveryRequested event = new RecoveryRequested(EventJson.newEventId(), clock.instant(), s.scenarioId(),
                s.clusterId(), s.riskIds(), s.crewIds(), deadlineSeconds, s.rosterVersion());
        send(Topics.RECOVERY_REQUESTED, s.clusterId(), EventJson.write(event));
        return event;
    }

    public RulesChanged rulesChanged(String ruleSetId, int version, String approvedBy) {
        RulesChanged event = new RulesChanged(EventJson.newEventId(), clock.instant(), ruleSetId, version, approvedBy);
        send(Topics.RULES_CHANGED, ruleSetId, EventJson.write(event));
        return event;
    }

    private void send(String topic, String key, String payload) {
        try {
            kafka.send(topic, key, payload).get(10, TimeUnit.SECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new UpstreamException("interrupted while publishing to " + topic, e);
        } catch (ExecutionException | TimeoutException e) {
            throw new UpstreamException("could not publish to " + topic, e);
        }
    }
}
