// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Optional;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.notify.channel.Channel;
import dev.animesh.crewops.notify.channel.ChannelUnavailableException;
import dev.animesh.crewops.notify.channel.DeliveryException;
import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageStatus;
import dev.animesh.crewops.notify.store.MessageStore;

/**
 * Delivers due PENDING messages through the channel. A failure is retried with exponential back-off
 * (base, 2x base, 4x base ... capped); after the last allowed try the message is UNDELIVERED.
 * When the channel is protected (circuit open or bulkhead full) the message was not tried at all: it
 * stays PENDING with the same number of tries and comes round again after the base back-off.
 */
@Component
public class OutboxRelay {

    private static final Logger log = LoggerFactory.getLogger(OutboxRelay.class);

    private final MessageStore store;
    private final Channel channel;
    private final NotifyProperties.Relay props;
    private final Clock clock;
    private final Counter sent;
    private final Counter retried;
    private final Counter undelivered;
    private final Counter deferred;

    public OutboxRelay(MessageStore store, Channel channel, NotifyProperties props, Clock clock, MeterRegistry meters) {
        this.store = store;
        this.channel = channel;
        this.props = props.relay();
        this.clock = clock;
        this.sent = meters.counter("crewops.notify.delivery", "result", "sent");
        this.retried = meters.counter("crewops.notify.delivery", "result", "retry");
        this.undelivered = meters.counter("crewops.notify.delivery", "result", "undelivered");
        this.deferred = meters.counter("crewops.notify.delivery", "result", "deferred");
    }

    @Scheduled(fixedDelayString = "${crewops.notify.relay.poll-ms:2000}")
    public void poll() {
        if (props.enabled()) {
            relay();
        }
    }

    /** Delivers up to one batch of due messages; returns how many were attempted. */
    public int relay() {
        int attempted = 0;
        while (attempted < props.batchSize()) {
            Instant now = clock.instant();
            Optional<CrewMessage> next = store.claimDue(now, now.plus(props.lease()));
            if (next.isEmpty()) {
                break;
            }
            deliver(next.get());
            attempted++;
        }
        return attempted;
    }

    private void deliver(CrewMessage message) {
        int attempts = message.attempts() + 1;
        try {
            channel.deliver(message);
            store.markSent(message.messageId(), attempts, clock.instant());
            sent.increment();
        } catch (ChannelUnavailableException e) {
            store.markFailed(message.messageId(), message.attempts(), MessageStatus.PENDING,
                    clock.instant().plus(props.baseBackoff()));
            deferred.increment();
            log.info("message {} deferred: {}", message.messageId(), e.getMessage());
        } catch (DeliveryException | RuntimeException e) {
            if (attempts >= props.maxAttempts()) {
                store.markFailed(message.messageId(), attempts, MessageStatus.UNDELIVERED, null);
                undelivered.increment();
                log.warn("message {} to {} undelivered after {} tries: {}", message.messageId(), message.crewId(),
                        attempts, e.getMessage());
            } else {
                store.markFailed(message.messageId(), attempts, MessageStatus.PENDING, clock.instant().plus(backoff(attempts)));
                retried.increment();
            }
        }
    }

    /** Wait after the given number of failed tries. */
    public Duration backoff(int failedAttempts) {
        Duration wait = props.baseBackoff().multipliedBy(1L << Math.min(failedAttempts - 1, 30));
        return wait.compareTo(props.maxBackoff()) > 0 ? props.maxBackoff() : wait;
    }
}
