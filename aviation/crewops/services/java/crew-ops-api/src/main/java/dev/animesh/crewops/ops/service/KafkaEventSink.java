// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.time.Duration;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.springframework.kafka.core.KafkaTemplate;

import dev.animesh.crewops.ops.domain.UpstreamException;

/** Synchronous Kafka send; a failure is an UpstreamException. */
public class KafkaEventSink implements EventSink {

    private final KafkaTemplate<String, String> kafka;
    private final Duration timeout;

    public KafkaEventSink(KafkaTemplate<String, String> kafka, Duration timeout) {
        this.kafka = kafka;
        this.timeout = timeout;
    }

    @Override
    public void send(String topic, String key, String payload) {
        try {
            kafka.send(topic, key, payload).get(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new UpstreamException("interrupted while publishing to " + topic, e);
        } catch (ExecutionException | TimeoutException e) {
            throw new UpstreamException("could not publish to " + topic, e);
        }
    }
}
