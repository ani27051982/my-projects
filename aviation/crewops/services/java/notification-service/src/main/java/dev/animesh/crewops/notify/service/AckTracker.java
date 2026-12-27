// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import java.time.Clock;
import java.util.List;
import java.util.concurrent.atomic.AtomicLong;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageNotFoundException;
import dev.animesh.crewops.notify.domain.MessageStatus;
import dev.animesh.crewops.notify.domain.NotAcknowledgeableException;
import dev.animesh.crewops.notify.store.MessageStore;

/**
 * Records acknowledgements and escalates messages that stay unacknowledged too long. The number of
 * escalated, still unacknowledged messages is the gauge crewops.notify.escalated.
 */
@Component
public class AckTracker {

    private static final Logger log = LoggerFactory.getLogger(AckTracker.class);

    private final MessageStore store;
    private final NotifyProperties props;
    private final Clock clock;
    private final AtomicLong escalated = new AtomicLong();

    public AckTracker(MessageStore store, NotifyProperties props, Clock clock, MeterRegistry meters) {
        this.store = store;
        this.props = props;
        this.clock = clock;
        meters.gauge("crewops.notify.escalated", escalated);
    }

    public CrewMessage message(String messageId) {
        return store.find(messageId).orElseThrow(() -> new MessageNotFoundException(messageId));
    }

    /** SENT -> ACKED; acknowledging twice returns the acknowledged message again. */
    public CrewMessage ack(String messageId) {
        return store.ackIfSent(messageId, clock.instant()).orElseGet(() -> {
            CrewMessage current = message(messageId);
            if (current.status() == MessageStatus.ACKED) {
                return current;
            }
            throw new NotAcknowledgeableException(messageId, current.status());
        });
    }

    public List<CrewMessage> messagesFor(String crewId) {
        return store.byCrew(crewId);
    }

    @Scheduled(fixedDelayString = "${crewops.notify.ack-check-ms:60000}")
    public long check() {
        long flagged = store.escalateOverdue(clock.instant().minus(props.ackEscalateAfter()));
        if (flagged > 0) {
            log.warn("{} crew messages unacknowledged after {}; escalated", flagged, props.ackEscalateAfter());
        }
        escalated.set(store.countEscalatedOpen());
        return flagged;
    }

    public long escalatedOpen() {
        return escalated.get();
    }
}
