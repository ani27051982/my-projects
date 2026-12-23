// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

/** Consumes operational events; failures are retried and then dead-lettered by the error handler. */
@Component
@ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
public class EventIntakeListener {
    private static final Logger LOG = LoggerFactory.getLogger(EventIntakeListener.class);
    private final EventIntakeService intake;
    private final EventAssessor assessor;

    public EventIntakeListener(EventIntakeService intake, EventAssessor assessor) {
        this.intake = intake;
        this.assessor = assessor;
    }

    @KafkaListener(topics = "${commerce.events.topic}", groupId = "${commerce.events.group-id}",
            concurrency = "${commerce.events.at-once}")
    public void onEvent(String value) {
        OperationalEvent event = intake.parse(value);
        // Assess outside the database transaction; a slow or missing agent service never blocks intake.
        EventAssessment assessment = assessor.assess(event).orElse(null);
        try {
            if (!intake.process(event, assessment)) LOG.info("Skipped already processed event {}", event.eventId());
        } catch (EventIntakeService.DuplicateEventException duplicate) {
            LOG.info("Skipped event {} stored by a parallel consumer", event.eventId());
        }
    }
}
