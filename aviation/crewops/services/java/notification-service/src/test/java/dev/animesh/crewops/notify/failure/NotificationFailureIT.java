// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.failure;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.data.mongodb.core.query.Criteria.where;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Properties;
import java.util.UUID;

import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.serialization.StringSerializer;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Bean;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.Network;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.mongodb.MongoDBContainer;

import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.FailureLab;
import dev.animesh.crewops.common.testing.FailureLab.Link;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageStatus;
import dev.animesh.crewops.notify.store.MessageStore;

/**
 * notification-service with Kafka behind Toxiproxy. While its link to Kafka is cut the service stays
 * up and keeps delivering the messages it already holds; roster changes published meanwhile wait in
 * Kafka and become PENDING messages, then SENT, once the link is back. Nothing is lost or doubled.
 */
@SpringBootTest(properties = {"crewops.notify.relay.enabled=true", "crewops.notify.relay.poll-ms=200",
        "crewops.notify.relay.base-backoff=200ms", "crewops.notify.live.enabled=false"})
@AutoConfigureMockMvc
@ActiveProfiles("test")
class NotificationFailureIT {

    static final Network NETWORK = Network.newNetwork();
    static final FailureLab LAB = FailureLab.startOrNull(NETWORK);
    static Link kafkaLink;
    static KafkaContainer kafka;
    static MongoDBContainer mongo;

    static {
        if (LAB != null) {
            kafkaLink = LAB.link("kafka", "kafka:19092");
            kafka = new KafkaContainer("apache/kafka:3.9.1").withNetwork(NETWORK)
                    .withListener("kafka:19092", kafkaLink::hostAndPort);
            mongo = new MongoDBContainer("mongo:8");
            kafka.start();
            mongo.start();
        }
    }

    @TestConfiguration(proxyBeanMethods = false)
    static class Topics_ {
        @Bean
        KafkaAdmin.NewTopics failureTopics() {
            return new KafkaAdmin.NewTopics(topic(Topics.ROSTER_CHANGED), topic(Topics.BRIEFING_READY));
        }

        private static NewTopic topic(String name) {
            return TopicBuilder.name(name).partitions(1).replicas(1).build();
        }
    }

    @DynamicPropertySource
    static void props(DynamicPropertyRegistry r) {
        r.add("spring.kafka.bootstrap-servers", kafkaLink::hostAndPort);
        r.add("spring.mongodb.uri", () -> mongo.getReplicaSetUrl("crewops"));
    }

    @Autowired
    MockMvc mvc;

    @Autowired
    MongoTemplate mongoTemplate;

    @Autowired
    MessageStore store;

    @BeforeAll
    static void requireToxiproxy() {
        FailureLab.assumeRunning(LAB);
    }

    @AfterEach
    void restore() {
        kafkaLink.restore();
    }

    @AfterAll
    static void stop() {
        if (LAB != null) {
            LAB.close();
            kafka.close();
            mongo.close();
        }
        NETWORK.close();
    }

    @Test
    void withKafkaCutOffMessagesWaitAndAreDeliveredOnceItReturns() throws Exception {
        // A roster change before the cut is delivered as usual (the consumer is up and assigned).
        publish("opt-before", "C-100");
        FailureLab.await(Duration.ofSeconds(60), () -> sent("opt-before") == 1, "first change delivered");

        kafkaLink.cut();
        // A message already held is still delivered: the relay needs MongoDB and the channel, not Kafka.
        store.insertIfAbsent(CrewMessage.pending(UUID.randomUUID().toString(), "C-200", "opt-held", 7, "held",
                Instant.now()));
        FailureLab.await(Duration.ofSeconds(20), () -> sent("opt-held") == 1, "held message delivered during the cut");

        // Published while the service cannot reach Kafka: it waits in the topic.
        publish("opt-during", "C-301", "C-302");
        Thread.sleep(3000);
        assertThat(count("opt-during")).isZero();
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());

        kafkaLink.restore();
        FailureLab.await(Duration.ofSeconds(90), () -> sent("opt-during") == 2,
                "changes published during the cut delivered after it");
        assertThat(count("opt-during")).as("one message per crew, no duplicates").isEqualTo(2);
    }

    private long count(String optionId) {
        return mongoTemplate.count(new Query(where("option_id").is(optionId)), CrewMessage.class);
    }

    private long sent(String optionId) {
        return mongoTemplate.count(new Query(where("option_id").is(optionId).and("status").is(MessageStatus.SENT)),
                CrewMessage.class);
    }

    /** Publishes straight to the broker's own listener, not through the proxy. */
    private static void publish(String optionId, String... crews) throws Exception {
        Properties p = new Properties();
        p.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, kafka.getBootstrapServers());
        p.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        p.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        String crewIds = String.join("\", \"", List.of(crews));
        try (KafkaProducer<String, String> producer = new KafkaProducer<>(p)) {
            producer.send(new ProducerRecord<>(Topics.ROSTER_CHANGED, optionId, """
                    {"event_id": "e-%s", "occurred_at": "2026-03-02T10:00:00Z", "option_id": "%s",
                     "roster_version": 130, "crew_ids": ["%s"], "changes": []}""".formatted(optionId, optionId, crewIds)))
                    .get();
        }
    }

}
