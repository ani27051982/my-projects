// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import com.animesh.commerce.events.InvalidEventException;
import jakarta.validation.Validator;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.ObjectMapper;

/** Reads what the workers report. Unreadable messages go straight to the topic's dead-letter topic. */
@Component
@ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
public class InvestigationListener {
    private final InvestigationService investigations;
    private final ObjectMapper json;
    private final Validator validator;

    public InvestigationListener(InvestigationService investigations, ObjectMapper json, Validator validator) {
        this.investigations = investigations;
        this.json = json;
        this.validator = validator;
    }

    @KafkaListener(topics = InvestigationMessages.PROGRESS, groupId = "commerce-api-progress")
    public void onProgress(String value) {
        investigations.progress(read(value, InvestigationMessages.Progress.class));
    }

    @KafkaListener(topics = InvestigationMessages.RESULTS, groupId = "commerce-api-results")
    public void onResult(String value) {
        investigations.apply(read(value, InvestigationMessages.Result.class));
    }

    private <T> T read(String value, Class<T> type) {
        T message;
        try {
            message = json.readValue(value, type);
        } catch (JacksonException error) {
            throw new InvalidEventException("Not a readable " + type.getSimpleName());
        }
        if (message == null || !validator.validate(message).isEmpty()) {
            throw new InvalidEventException("Not a valid " + type.getSimpleName());
        }
        return message;
    }
}
