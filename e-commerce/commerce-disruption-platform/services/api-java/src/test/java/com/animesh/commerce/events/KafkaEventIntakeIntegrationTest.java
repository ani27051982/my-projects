// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.animesh.commerce.casework.DisruptionCaseRepository;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.Map;
import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.test.EmbeddedKafkaBroker;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.kafka.test.utils.KafkaTestUtils;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/** Real Kafka (embedded broker) and real PostgreSQL: events open cases once, bad events are dead-lettered. */
@SpringBootTest(properties = {
        "commerce.events.enabled=true",
        "commerce.events.retry-interval-ms=100",
        "spring.kafka.bootstrap-servers=${spring.embedded.kafka.brokers}",
        "management.health.redis.enabled=false"})
@EmbeddedKafka(partitions = 1)
class KafkaEventIntakeIntegrationTest {
    private static final String TOPIC = "commerce.operational-events";
    private static final EmbeddedPostgres POSTGRES = start();

    @Autowired private KafkaTemplate<String, String> kafka;
    @Autowired private EmbeddedKafkaBroker broker;
    @Autowired private DisruptionCaseRepository cases;
    @Autowired private CaseEventRepository events;

    private static EmbeddedPostgres start() {
        try {
            return EmbeddedPostgres.start();
        } catch (IOException error) {
            throw new IllegalStateException("Embedded PostgreSQL did not start", error);
        }
    }

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl("postgres", "postgres"));
        registry.add("spring.datasource.username", () -> "postgres");
        registry.add("spring.datasource.password", () -> "postgres");
    }

    @AfterAll
    static void stop() throws IOException {
        POSTGRES.close();
    }

    @Test
    void eventsOpenCasesOnceAndBadEventsGoToTheDeadLetterTopic() throws Exception {
        String now = Instant.now().minusSeconds(60).toString();
        String event = EventIntakeServiceTest.json("evt-k1", now, "shipment-77").replace("tenant-a", "tenant-k");
        kafka.send(TOPIC, "shipment-77", event).get();
        kafka.send(TOPIC, "shipment-77", event).get();
        kafka.send(TOPIC, "shipment-77", EventIntakeServiceTest.json("evt-k2", now, "shipment-77")
                .replace("tenant-a", "tenant-k")).get();
        kafka.send(TOPIC, "bad", "{\"schemaVersion\":9}").get();

        long deadline = System.currentTimeMillis() + 30_000;
        while (events.count() < 2 && System.currentTimeMillis() < deadline) Thread.sleep(200);
        assertEquals(1, cases.findAllByTenantIdOrderByCreatedAtDesc("tenant-k").size());
        String caseId = cases.findAllByTenantIdOrderByCreatedAtDesc("tenant-k").get(0).getId();
        assertEquals(2, events.findAllByTenantIdAndCaseIdOrderByOccurredAtAsc("tenant-k", caseId).size());

        Map<String, Object> props = KafkaTestUtils.consumerProps(broker, "dlt-check", true);
        props.put("auto.offset.reset", "earliest");
        try (Consumer<String, String> consumer = new DefaultKafkaConsumerFactory<String, String>(props,
                new org.apache.kafka.common.serialization.StringDeserializer(),
                new org.apache.kafka.common.serialization.StringDeserializer()).createConsumer()) {
            consumer.subscribe(java.util.List.of(TOPIC + ".dlt"));
            ConsumerRecord<String, String> dead = KafkaTestUtils.getSingleRecord(consumer, TOPIC + ".dlt",
                    Duration.ofSeconds(30));
            assertEquals("{\"schemaVersion\":9}", dead.value());
            assertTrue(dead.headers().lastHeader("kafka_dlt-exception-message") != null);
        }
    }
}
