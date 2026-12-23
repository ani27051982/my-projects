// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/** Runs the relay every second and the clean-up every hour. Off in tests, which call it directly. */
@Component
@ConditionalOnProperty(name = "corridor.outbox.scheduler-enabled", havingValue = "true", matchIfMissing = true)
public class OutboxScheduler {
    private final OutboxRelay relay;

    public OutboxScheduler(OutboxRelay relay) {
        this.relay = relay;
    }

    @Scheduled(fixedDelayString = "${corridor.outbox.poll-interval:PT1S}")
    public void relay() {
        while (relay.relayDue() > 0) {
            // keep going until nothing is due
        }
    }

    @Scheduled(fixedDelayString = "${corridor.outbox.clean-up-interval:PT1H}")
    public void cleanUp() {
        relay.cleanUp();
    }
}
