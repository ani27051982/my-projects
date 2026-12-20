// Author: Animesh Kumar Dubey
package com.animesh.payments.events;

import com.animesh.payments.events.EventMessages.AttemptOutcome;
import com.animesh.payments.events.EventMessages.PayoutFinished;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;
import java.time.Clock;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;
import tools.jackson.databind.ObjectMapper;

/**
 * Sends events to Kafka, keyed by route for attempts and by payout for status changes, so each
 * key keeps its order. Sends are asynchronous; a failed send is logged and the payout result,
 * already stored in PostgreSQL, is unaffected, even when the producer cannot be created.
 */
@Component
@ConditionalOnProperty(name = "corridor.events.enabled", havingValue = "true")
public class KafkaEventPublisher implements EventPublisher {
    private static final Logger LOG = LoggerFactory.getLogger(KafkaEventPublisher.class);
    private final KafkaTemplate<String, String> kafka;
    private final ObjectMapper json;
    private final Clock clock;

    public KafkaEventPublisher(KafkaTemplate<String, String> kafka, ObjectMapper json, Clock clock) {
        this.kafka = kafka;
        this.json = json;
        this.clock = clock;
    }

    @Override
    public void attemptRecorded(Payout payout, Attempt attempt, String partner) {
        send(ATTEMPT_TOPIC, attempt.getRouteId(), AttemptOutcome.of(payout, attempt, partner, clock.instant()));
    }

    @Override
    public void payoutFinished(Payout payout) {
        send(PAYOUT_TOPIC, payout.getId().toString(), PayoutFinished.of(payout, clock.instant()));
    }

    private void send(String topic, String key, Object event) {
        try {
            kafka.send(topic, key, json.writeValueAsString(event)).whenComplete((result, error) -> {
                if (error != null) {
                    LOG.warn("Could not publish to {}: {}", topic, error.getMessage());
                }
            });
        } catch (RuntimeException error) {
            // A broken producer must never fail a payout whose result is already stored.
            LOG.warn("Could not publish to {}: {}", topic, error.getMessage());
        }
    }
}
