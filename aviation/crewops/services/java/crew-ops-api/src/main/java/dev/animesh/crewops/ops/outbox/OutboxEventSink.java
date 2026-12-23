// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.outbox;

import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import dev.animesh.crewops.ops.repo.OutboxRepository;
import dev.animesh.crewops.ops.service.EventSink;

/**
 * Writes the event as an outbox row in the caller's transaction, so the event exists if and only if
 * the scenario or approval it describes was committed. Refuses to run outside a transaction.
 */
@Component
public class OutboxEventSink implements EventSink {

    private final OutboxRepository outbox;

    public OutboxEventSink(OutboxRepository outbox) {
        this.outbox = outbox;
    }

    @Override
    public void send(String topic, String key, String payload) {
        if (!TransactionSynchronizationManager.isActualTransactionActive()) {
            throw new IllegalStateException("outbox rows must be written inside the business transaction");
        }
        outbox.insert(topic, key, payload);
    }
}
