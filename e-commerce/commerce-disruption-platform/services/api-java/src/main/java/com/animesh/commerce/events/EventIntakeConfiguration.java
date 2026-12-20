// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import java.time.Clock;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.common.TopicPartition;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.kafka.listener.DeadLetterPublishingRecoverer;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.util.backoff.FixedBackOff;

/** Topics, bounded retries and the dead-letter topic for operational event intake. */
@Configuration
public class EventIntakeConfiguration {
    @Bean
    @ConditionalOnMissingBean
    Clock clock() {
        return Clock.systemUTC();
    }

    @Bean
    @ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
    NewTopic operationalEventsTopic(@Value("${commerce.events.topic}") String topic) {
        return TopicBuilder.name(topic).partitions(3).replicas(1).build();
    }

    @Bean
    @ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
    NewTopic operationalEventsDeadLetterTopic(@Value("${commerce.events.topic}") String topic) {
        return TopicBuilder.name(deadLetterTopic(topic)).partitions(3).replicas(1).build();
    }

    /** Retries a failing record twice, one second apart, then publishes it to the dead-letter topic. */
    @Bean
    @ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
    DefaultErrorHandler eventErrorHandler(KafkaOperations<Object, Object> template,
                                          @Value("${commerce.events.retry-interval-ms:1000}") long interval) {
        DeadLetterPublishingRecoverer recoverer = new DeadLetterPublishingRecoverer(template,
                (record, error) -> new TopicPartition(deadLetterTopic(record.topic()), record.partition()));
        DefaultErrorHandler handler = new DefaultErrorHandler(recoverer, new FixedBackOff(interval, 2));
        handler.addNotRetryableExceptions(InvalidEventException.class);
        return handler;
    }

    static String deadLetterTopic(String topic) {
        return topic + ".dlt";
    }
}
