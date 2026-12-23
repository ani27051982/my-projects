// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.support;

import java.time.Instant;
import java.time.temporal.ChronoUnit;

import org.apache.kafka.clients.admin.NewTopic;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.context.annotation.Primary;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.mongodb.MongoDBContainer;

import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.notify.domain.CrewMessage;

/** Shared MongoDB and Kafka containers and one cached Spring context. */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@Import(IntegrationTestBase.Beans.class)
public abstract class IntegrationTestBase {

    @ServiceConnection
    public static final MongoDBContainer MONGO = new MongoDBContainer("mongo:8");

    @ServiceConnection
    public static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:3.9.1");

    static {
        MONGO.start();
        KAFKA.start();
    }

    @TestConfiguration(proxyBeanMethods = false)
    static class Beans {

        @Bean
        @Primary
        MutableClock mutableClock() {
            return new MutableClock();
        }

        @Bean
        KafkaAdmin.NewTopics topics() {
            return new KafkaAdmin.NewTopics(topic(Topics.ROSTER_CHANGED), topic(Topics.BRIEFING_READY),
                    topic(Topics.RISK_ITEMS), topic(Topics.RECOVERY_OPTIONS));
        }

        @Bean
        KafkaTemplate<String, String> testKafkaTemplate(
                org.springframework.kafka.core.ProducerFactory<String, String> producers) {
            return new KafkaTemplate<>(producers);
        }

        private static NewTopic topic(String name) {
            return TopicBuilder.name(name).partitions(1).replicas(1).build();
        }
    }

    @Autowired
    protected MockMvc mvc;

    @Autowired
    protected MongoTemplate mongo;

    @Autowired
    protected KafkaTemplate<String, String> kafka;

    @Autowired
    protected MutableClock clock;

    @BeforeEach
    void resetState() {
        mongo.remove(new Query(), CrewMessage.class);
        clock.set(Instant.now().truncatedTo(ChronoUnit.MILLIS));
    }
}
