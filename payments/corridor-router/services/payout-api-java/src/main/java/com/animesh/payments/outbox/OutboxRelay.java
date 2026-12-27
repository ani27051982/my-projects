// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import com.animesh.payments.outbox.ChannelSender.PostponedException;
import com.animesh.payments.outbox.OutboxEvent.Channel;
import java.time.Clock;
import java.time.Instant;
import java.util.EnumMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Sends what the outbox holds. A batch is claimed in one short transaction, sent outside any
 * transaction and all at once, and each result is saved by itself, so a slow receiver does not hold up
 * the database. A batch waits for its slowest event, so every channel has batches of its own: while
 * Kafka is away, webhooks still go out. Every event is sent at least once and carries its id, so a
 * receiver can drop a repeat.
 */
@Component
public class OutboxRelay implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger(OutboxRelay.class);
    private final OutboxRepository outbox;
    private final Map<Channel, ChannelSender> senders = new EnumMap<>(Channel.class);
    private final TransactionTemplate transaction;
    private final OutboxProperties settings;
    private final Clock clock;
    private final ExecutorService workers = Executors.newVirtualThreadPerTaskExecutor();

    public OutboxRelay(OutboxRepository outbox, List<ChannelSender> senders, TransactionTemplate transaction,
            OutboxProperties settings, Clock clock) {
        this.outbox = outbox;
        senders.forEach(sender -> this.senders.put(sender.channel(), sender));
        this.transaction = transaction;
        this.settings = settings;
        this.clock = clock;
    }

    /** Sends one batch of due events of a channel and returns how many there were. */
    public int relayDue(Channel channel) {
        List<OutboxEvent> due = transaction.execute(tx -> claim(channel));
        List<? extends java.util.concurrent.Future<?>> running =
                due.stream().map(event -> workers.submit(() -> relay(event))).toList();
        for (var task : running) {
            try {
                task.get();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
                break; // the claims run out and another replica picks the events up
            } catch (java.util.concurrent.ExecutionException error) {
                LOG.warn("Could not save the result of an outbox event", error.getCause());
            }
        }
        return due.size();
    }

    private List<OutboxEvent> claim(Channel channel) {
        Instant now = clock.instant();
        List<UUID> ids = outbox.lockDue(channel.name(), now, settings.batch());
        if (ids.isEmpty()) {
            return List.of();
        }
        outbox.claim(ids, now.plus(settings.claimFor()));
        return outbox.findAllById(ids);
    }

    private void relay(OutboxEvent event) {
        ChannelSender sender = senders.get(event.getChannel());
        try {
            sender.send(event);
            event.sent(clock.instant());
        } catch (PostponedException paused) {
            event.postponed(paused.getMessage(), clock.instant().plus(paused.getWait()));
        } catch (Exception error) {
            event.failed(error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage(),
                    clock.instant(), sender.firstWait(), sender.maxAttempts());
            LOG.warn("Outbox event {} for {} not sent, try {}: {}", event.getId(), event.getChannel(),
                    event.getAttempts(), event.getLastError());
        }
        transaction.executeWithoutResult(tx -> outbox.save(event));
    }

    /** Removes events that were sent long ago. */
    public int cleanUp() {
        return transaction.execute(tx -> outbox.deleteSentBefore(clock.instant().minus(settings.keepSentFor())));
    }

    @Override
    public void close() {
        workers.shutdown();
    }
}
