// Author: Animesh Kumar Dubey
package com.animesh.commerce.config;

import com.animesh.commerce.investigation.InvestigationService;
import com.animesh.commerce.knowledge.KnowledgeSaga;
import com.animesh.commerce.outbox.OutboxRelay;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Everything that runs on a timer. Each job claims its rows, so several replicas can run it at once. */
@Component
@EnableScheduling
@ConditionalOnProperty(name = "commerce.schedules.enabled", havingValue = "true", matchIfMissing = true)
public class Schedules {
    private final OutboxRelay outbox;
    private final KnowledgeSaga knowledge;
    private final InvestigationService investigations;

    public Schedules(OutboxRelay outbox, KnowledgeSaga knowledge, InvestigationService investigations) {
        this.outbox = outbox;
        this.knowledge = knowledge;
        this.investigations = investigations;
    }

    @Scheduled(fixedDelayString = "${commerce.schedules.outbox:PT0.5S}")
    public void sendOutbox() {
        while (outbox.relayDue() > 0) {
            // keep going until nothing is due
        }
    }

    @Scheduled(fixedDelayString = "${commerce.schedules.knowledge:PT1S}")
    public void runKnowledgeSaga() {
        while (knowledge.runDue() > 0) {
            // keep going until nothing is due
        }
    }

    @Scheduled(fixedDelayString = "${commerce.schedules.expiry:PT15S}")
    public void expireInvestigations() {
        investigations.expire();
    }

    @Scheduled(fixedDelayString = "PT1H")
    public void cleanUp() {
        outbox.cleanUp();
    }
}
