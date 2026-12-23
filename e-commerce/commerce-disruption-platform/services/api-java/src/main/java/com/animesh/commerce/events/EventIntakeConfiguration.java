// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import com.animesh.commerce.investigation.InvestigationMessages;
import com.animesh.commerce.outbox.OutboxWriter;
import java.time.Clock;
import java.util.stream.Stream;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.common.TopicPartition;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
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

    /** Every topic this service reads or writes, each with a dead-letter topic of the same size. */
    @Bean
    @ConditionalOnProperty(name = "commerce.events.enabled", havingValue = "true")
    KafkaAdmin.NewTopics topics(@Value("${commerce.events.topic}") String events,
                                @Value("${commerce.events.replicas:1}") int replicas) {
        return new KafkaAdmin.NewTopics(Stream.of(events, OutboxWriter.CASE_TOPIC, InvestigationMessages.REQUESTS,
                        InvestigationMessages.PROGRESS, InvestigationMessages.RESULTS)
                .flatMap(name -> Stream.of(name, deadLetterTopic(name)))
                .map(name -> TopicBuilder.name(name).partitions(3).replicas(replicas).build())
                .toArray(NewTopic[]::new));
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

    /**
     * A thread for each timer. The usual single one would stand still while the outbox waits for a Kafka
     * that is away, and investigations have to expire in time.
     */
    @Bean
    ThreadPoolTaskScheduler taskScheduler() {
        ThreadPoolTaskScheduler scheduler = new ThreadPoolTaskScheduler();
        scheduler.setPoolSize(4);
        scheduler.setThreadNamePrefix("timer-");
        return scheduler;
    }
}
