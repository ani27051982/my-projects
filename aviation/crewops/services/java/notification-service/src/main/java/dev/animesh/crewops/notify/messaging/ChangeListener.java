// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.messaging;

import java.time.Clock;
import java.util.UUID;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.common.events.BriefingReady;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RosterChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.service.BriefingTracker;
import dev.animesh.crewops.notify.service.MessageComposer;
import dev.animesh.crewops.notify.store.MessageStore;

/**
 * Turns roster.changed.v1 into one PENDING message per affected crew (idempotent by option and
 * crew). Notes the latest briefing from briefing.ready.v1 in a consumer group of this replica's own,
 * read from the start, so every replica knows it, also after a restart.
 */
@Component
public class ChangeListener {

    private static final Logger log = LoggerFactory.getLogger(ChangeListener.class);

    private final MessageStore store;
    private final MessageComposer composer;
    private final BriefingTracker briefings;
    private final Clock clock;
    private final Counter created;
    private final Counter duplicates;

    public ChangeListener(MessageStore store, MessageComposer composer, BriefingTracker briefings, Clock clock,
                          MeterRegistry meters) {
        this.store = store;
        this.composer = composer;
        this.briefings = briefings;
        this.clock = clock;
        this.created = meters.counter("crewops.notify.messages.created");
        this.duplicates = meters.counter("crewops.notify.messages.duplicate");
    }

    @KafkaListener(topics = Topics.ROSTER_CHANGED, groupId = "${spring.application.name}")
    public void onRosterChanged(String payload) {
        RosterChanged event = EventJson.read(payload, RosterChanged.class);
        for (String crew : event.crewIds()) {
            CrewMessage message = CrewMessage.pending(UUID.randomUUID().toString(), crew, event.optionId(),
                    event.rosterVersion(), composer.compose(event, crew, briefings.latest()), clock.instant());
            if (store.insertIfAbsent(message)) {
                created.increment();
            } else {
                duplicates.increment();
            }
        }
    }

    /** An unreadable briefing is left out, not dead-lettered: every replica reads it again at every start. */
    @KafkaListener(id = "briefings", idIsGroup = false, topics = Topics.BRIEFING_READY,
            groupId = "${spring.application.name}-briefings-${random.uuid}")
    public void onBriefingReady(String payload) {
        try {
            briefings.note(EventJson.read(payload, BriefingReady.class));
        } catch (RuntimeException e) {
            log.warn("a briefing event is left out: {}", e.getMessage());
        }
    }
}
