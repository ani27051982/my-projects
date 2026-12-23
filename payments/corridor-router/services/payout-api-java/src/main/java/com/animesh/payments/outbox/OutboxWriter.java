// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.events.EventMessages.AttemptOutcome;
import com.animesh.payments.events.EventMessages.PayoutFinished;
import com.animesh.payments.outbox.OutboxEvent.Channel;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.webhook.WebhookService;
import java.time.Clock;
import java.time.Instant;
import java.util.UUID;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;
import tools.jackson.databind.ObjectMapper;

/**
 * Saves events in the same transaction as the change they describe: either both are stored or
 * neither is. {@link OutboxRelay} sends them afterwards.
 */
@Component
public class OutboxWriter {
    public static final String ATTEMPT_TOPIC = "corridor.attempt-outcomes";
    public static final String PAYOUT_TOPIC = "corridor.payout-events";
    private final OutboxRepository outbox;
    private final ObjectMapper json;
    private final Clock clock;
    private final boolean eventsEnabled;

    public OutboxWriter(OutboxRepository outbox, ObjectMapper json, Clock clock, CorridorProperties properties) {
        this.outbox = outbox;
        this.json = json;
        this.clock = clock;
        this.eventsEnabled = properties.events().enabled();
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void attemptRecorded(Payout payout, Attempt attempt, String partner) {
        if (eventsEnabled) {
            Instant now = clock.instant();
            UUID id = UUID.randomUUID();
            save(id, payout, Channel.KAFKA, ATTEMPT_TOPIC, attempt.getRouteId(), "attempt.recorded",
                    AttemptOutcome.of(id, payout, attempt, partner, now), now);
        }
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void payoutFinished(Payout payout) {
        Instant now = clock.instant();
        if (eventsEnabled) {
            UUID id = UUID.randomUUID();
            save(id, payout, Channel.KAFKA, PAYOUT_TOPIC, payout.getId().toString(), WebhookService.EVENT,
                    PayoutFinished.of(id, payout, now), now);
        }
        if (payout.getCallbackUrl() != null) {
            save(UUID.randomUUID(), payout, Channel.WEBHOOK, payout.getCallbackUrl(), payout.getId().toString(),
                    WebhookService.EVENT, WebhookService.body(payout, now), now);
        }
    }

    private void save(UUID id, Payout payout, Channel channel, String destination, String key, String type,
            Object body, Instant now) {
        outbox.save(new OutboxEvent(id, payout.getId(), payout.getMerchantId(), channel, destination, key, type,
                json.writeValueAsString(body), now));
    }
}
