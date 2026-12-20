// Author: Animesh Kumar Dubey
package com.animesh.payments.events;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** Used when Kafka is switched off, for example in unit tests and the minimal local stack. */
@Component
@ConditionalOnProperty(name = "corridor.events.enabled", havingValue = "false", matchIfMissing = true)
public class NoopEventPublisher implements EventPublisher {
    @Override
    public void attemptRecorded(Payout payout, Attempt attempt, String partner) {
        // events are off
    }

    @Override
    public void payoutFinished(Payout payout) {
        // events are off
    }
}
