// Author: Animesh Kumar Dubey
package com.animesh.exam.review;

import com.animesh.exam.support.TransactionRetry;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

/** Brings the AI service's signals to the review queue. Repeats change nothing, see ReviewService. */
@Component
public class RiskSignalListener {
    public static final String TOPIC = "proctor.signal.generated.v1";
    private final ReviewService reviews;
    private final TransactionRetry retry;
    private final ObjectMapper mapper;

    public RiskSignalListener(ReviewService reviews, TransactionRetry retry, ObjectMapper mapper) {
        this.reviews = reviews;
        this.retry = retry;
        this.mapper = mapper;
    }

    @KafkaListener(topics = TOPIC, groupId = "exam-api-review-v1")
    public void onSignal(String message) throws JsonProcessingException {
        Envelope envelope = mapper.readValue(message, Envelope.class);
        if (envelope.tenantId() == null || envelope.payload() == null || envelope.payload().attemptId() == null) {
            throw new IllegalArgumentException("risk signal without a tenant or an attempt");
        }
        retry.execute(() -> {
            reviews.applySignal(envelope.tenantId(), envelope.payload());
            return null;
        });
    }

    record Envelope(String tenantId, RiskSignal payload) { }
}
