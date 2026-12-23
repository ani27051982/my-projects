// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.messaging;

import java.time.Clock;
import java.util.UUID;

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
 * crew) and notes the latest briefing from briefing.ready.v1.
 */
@Component
public class ChangeListener {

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

    @KafkaListener(topics = Topics.BRIEFING_READY, groupId = "${spring.application.name}")
    public void onBriefingReady(String payload) {
        briefings.note(EventJson.read(payload, BriefingReady.class).briefingId());
    }
}
