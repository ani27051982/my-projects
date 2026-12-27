// Author: Animesh Kumar Dubey
package com.animesh.commerce.outbox;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;
import java.nio.charset.StandardCharsets;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.Executor;
import java.util.concurrent.TimeUnit;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Sends what the outbox holds. A batch is claimed in one short transaction and sent outside of it, so
 * a slow broker never holds a database lock. Every message is sent at least once and carries an id, so
 * a consumer can drop a repeat. Messages with the same topic and key leave one after the other.
 */
@Component
public class OutboxRelay {
    private static final Logger LOG = LoggerFactory.getLogger(OutboxRelay.class);
    private static final int BATCH = 50;
    /** Longer than the broker may take to answer, or two replicas could send one message. */
    private static final Duration CLAIM = Duration.ofSeconds(60);
    private static final Duration KEEP_SENT = Duration.ofDays(7);
    private static final long ANSWER_SECONDS = 40;
    private final OutboxRepository outbox;
    private final KafkaOperations<Object, Object> kafka;
    private final TransactionTemplate transaction;
    private final Clock clock;
    /** A send can block while the broker is away, so each has a thread of its own. */
    private final Executor threads = Thread::startVirtualThread;

    public OutboxRelay(OutboxRepository outbox, KafkaOperations<Object, Object> kafka,
                       TransactionTemplate transaction, Clock clock, MeterRegistry meters) {
        this.outbox = outbox;
        this.kafka = kafka;
        this.transaction = transaction;
        this.clock = clock;
        Gauge.builder("commerce.outbox.oldest.seconds", this, OutboxRelay::oldestSeconds)
                .description("Age of the oldest message that still waits to be sent").register(meters);
    }

    /** Sends one batch of due messages and returns how many there were. */
    public int relayDue() {
        List<OutboxEvent> due = transaction.execute(tx -> claim());
        List<CompletableFuture<?>> sending = due.stream().<CompletableFuture<?>>map(event ->
                CompletableFuture.supplyAsync(() -> kafka.send(message(event)), threads)
                        .thenCompose(sent -> sent).orTimeout(ANSWER_SECONDS, TimeUnit.SECONDS)).toList();
        for (int i = 0; i < due.size(); i++) save(due.get(i), sending.get(i));
        return due.size();
    }

    private static ProducerRecord<Object, Object> message(OutboxEvent event) {
        ProducerRecord<Object, Object> message =
                new ProducerRecord<>(event.getTopic(), event.getEventKey(), event.getPayload());
        if (event.getTraceParent() != null) {
            message.headers().add("traceparent", event.getTraceParent().getBytes(StandardCharsets.US_ASCII));
        }
        return message;
    }

    private List<OutboxEvent> claim() {
        Instant now = clock.instant();
        List<UUID> ids = outbox.lockDue(now, BATCH);
        if (ids.isEmpty()) return List.of();
        outbox.claim(ids, now.plus(CLAIM));
        return outbox.findAllById(ids);
    }

    private void save(OutboxEvent event, CompletableFuture<?> sending) {
        Throwable error = sending.handle((sent, failure) -> failure).join();
        if (error == null) {
            event.sent(clock.instant());
        } else {
            event.failed(error.toString(), clock.instant());
            LOG.warn("Message {} for {} not sent, try {}", event.getId(), event.getTopic(), event.getAttempts());
        }
        transaction.executeWithoutResult(tx -> outbox.save(event));
    }

    /** Removes messages that were sent more than a week ago. */
    public int cleanUp() {
        return transaction.execute(tx -> outbox.deleteSentBefore(clock.instant().minus(KEEP_SENT)));
    }

    private double oldestSeconds() {
        Instant oldest = outbox.oldestWaiting();
        return oldest == null ? 0 : Math.max(0, Duration.between(oldest, clock.instant()).toMillis() / 1000.0);
    }
}
