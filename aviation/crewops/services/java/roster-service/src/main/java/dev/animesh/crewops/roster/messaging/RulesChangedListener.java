// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.messaging;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.roster.service.RuleSetProvider;

/** Activates an approved rule-set version and evicts the compiled guard. */
@Component
public class RulesChangedListener {

    private static final Logger log = LoggerFactory.getLogger(RulesChangedListener.class);

    private final RuleSetProvider rules;

    public RulesChangedListener(RuleSetProvider rules) {
        this.rules = rules;
    }

    @KafkaListener(topics = Topics.RULES_CHANGED, groupId = "${spring.application.name}")
    public void onRulesChanged(String payload) {
        RulesChanged event = EventJson.read(payload, RulesChanged.class);
        log.info("rules.changed.v1 {}:{} approved by {}", event.ruleSetId(), event.version(), event.approvedBy());
        rules.activate(event.ruleSetId(), event.version());
    }
}
