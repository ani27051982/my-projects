// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import com.animesh.payments.outbox.OutboxEvent.Channel;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

/**
 * Runs the relay every second, with a timer for each channel, and the clean-up every hour. Off in
 * most tests, which call the relay directly.
 */
@Component
@ConditionalOnProperty(name = "corridor.outbox.scheduler-enabled", havingValue = "true", matchIfMissing = true)
public class OutboxScheduler {
    private final OutboxRelay relay;

    public OutboxScheduler(OutboxRelay relay) {
        this.relay = relay;
    }

    @Scheduled(fixedDelayString = "${corridor.outbox.poll-interval:PT1S}")
    public void relayEvents() {
        relay(Channel.KAFKA);
    }

    @Scheduled(fixedDelayString = "${corridor.outbox.poll-interval:PT1S}")
    public void relayWebhooks() {
        relay(Channel.WEBHOOK);
    }

    private void relay(Channel channel) {
        while (relay.relayDue(channel) > 0) {
            // keep going until nothing is due
        }
    }

    @Scheduled(fixedDelayString = "${corridor.outbox.clean-up-interval:PT1H}")
    public void cleanUp() {
        relay.cleanUp();
    }
}
