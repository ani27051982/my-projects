// Author: Animesh Kumar Dubey
package com.animesh.payments.events;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;

/** Publishes payout and attempt events for the health worker, analytics and training data. */
public interface EventPublisher {
    String ATTEMPT_TOPIC = "corridor.attempt-outcomes";
    String PAYOUT_TOPIC = "corridor.payout-events";

    void attemptRecorded(Payout payout, Attempt attempt, String partner);

    void payoutFinished(Payout payout);
}
