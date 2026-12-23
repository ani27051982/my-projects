// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import java.time.Duration;
import java.util.concurrent.TimeUnit;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.stereotype.Component;

/** Publishes events and waits for the broker's acknowledgement. An event is never given up on. */
@Component
public class KafkaSender implements ChannelSender {
    private static final long ANSWER_SECONDS = 40; // above the producer's delivery timeout of 30 s
    private final KafkaTemplate<String, String> kafka;

    public KafkaSender(KafkaTemplate<String, String> kafka) {
        this.kafka = kafka;
    }

    @Override
    public OutboxEvent.Channel channel() {
        return OutboxEvent.Channel.KAFKA;
    }

    @Override
    public void send(OutboxEvent event) throws Exception {
        kafka.send(event.getDestination(), event.getEventKey(), event.getPayload())
                .get(ANSWER_SECONDS, TimeUnit.SECONDS);
    }

    @Override
    public Duration firstWait() {
        return Duration.ofSeconds(2);
    }

    @Override
    public int maxAttempts() {
        return 0;
    }
}
