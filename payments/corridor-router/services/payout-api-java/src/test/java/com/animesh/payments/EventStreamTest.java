// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.payments.config.LogExport;
import com.animesh.payments.outbox.OutboxRepository;
import com.animesh.payments.outbox.OutboxWriter;
import com.animesh.payments.saga.SagaMetrics;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.test.EmbeddedKafkaBroker;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.kafka.test.utils.KafkaTestUtils;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import tools.jackson.databind.JsonNode;

/** With the schedulers on and a real Kafka broker, events and log lines leave the service by themselves. */
@SpringBootTest(properties = {"spring.kafka.bootstrap-servers=${spring.embedded.kafka.brokers}",
        "corridor.outbox.poll-interval=PT0.1S", "corridor.outbox.keep-sent-for=PT0S",
        "corridor.outbox.clean-up-interval=PT0.5S", "corridor.saga.sweep-interval=PT0.2S",
        "corridor.saga.sweep-delay=PT0.1S", "corridor.saga.metrics-interval=PT0.2S",
        "management.logging.export.otlp.enabled=true",
        "management.opentelemetry.logging.export.schedule-delay=PT0.2S"})
@EmbeddedKafka(partitions = 1, topics = {OutboxWriter.ATTEMPT_TOPIC, OutboxWriter.PAYOUT_TOPIC})
class EventStreamTest extends PlatformTest {
    private static final List<String> LOGS = new CopyOnWriteArrayList<>();
    private static final HttpServer COLLECTOR = startCollector();
    @Autowired
    private EmbeddedKafkaBroker broker;
    @Autowired
    private OutboxRepository outbox;
    @Autowired
    private SagaMetrics metrics;
    @Autowired
    private LogExport logExport;

    private static HttpServer startCollector() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/v1/logs", exchange -> {
                LOGS.add(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                exchange.sendResponseHeaders(200, -1);
                exchange.close();
            });
            server.start();
            return server;
        } catch (java.io.IOException error) {
            throw new IllegalStateException(error);
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        platform(registry, "events_it");
        registry.add("corridor.outbox.scheduler-enabled", () -> "true");
        registry.add("corridor.saga.scheduler-enabled", () -> "true");
        registry.add("management.opentelemetry.logging.export.otlp.endpoint",
                () -> "http://127.0.0.1:" + COLLECTOR.getAddress().getPort() + "/v1/logs");
    }

    @Test
    void attemptsAndResultsReachKafka() throws Exception {
        String id = id(create("it-key", "idem-events-01", body("800", "TEST-CLOSED-1", "FAMILY", "Asha Rao"))
                .andExpect(status().isCreated()));
        Map<String, Object> settings = new HashMap<>(KafkaTestUtils.consumerProps(broker, "events-test", true));
        settings.put("auto.offset.reset", "earliest");
        settings.put("key.deserializer", org.apache.kafka.common.serialization.StringDeserializer.class);
        settings.put("value.deserializer", org.apache.kafka.common.serialization.StringDeserializer.class);
        try (var consumer = new DefaultKafkaConsumerFactory<String, String>(settings).createConsumer()) {
            broker.consumeFromAllEmbeddedTopics(consumer);
            Map<String, ConsumerRecord<String, String>> byTopic = new HashMap<>();
            KafkaTestUtils.getRecords(consumer, Duration.ofSeconds(20), 2).forEach(r -> byTopic.put(r.topic(), r));
            ConsumerRecord<String, String> attempt = byTopic.get(OutboxWriter.ATTEMPT_TOPIC);
            JsonNode event = JSON.readTree(attempt.value());
            assertThat(attempt.key()).isEqualTo("atlas-swift");
            assertThat(event.get("schemaVersion").asInt()).isEqualTo(2);
            assertThat(event.get("eventId").asString()).hasSize(36);
            assertThat(event.get("status").asString()).isEqualTo("HARD_FAILED");
            assertThat(event.get("success").asBoolean()).isFalse();
            assertThat(event.get("amountCurrency").asString()).isEqualTo("EUR");
            ConsumerRecord<String, String> payout = byTopic.get(OutboxWriter.PAYOUT_TOPIC);
            assertThat(payout.key()).isEqualTo(id);
            assertThat(payout.value()).contains("\"amountCurrency\":\"EUR\"").contains("FAILED").doesNotContain("Asha").doesNotContain("TEST-CLOSED");
        }
        for (int i = 0; i < 100 && outbox.count() > 0; i++) {
            Thread.sleep(100);
        }
        assertThat(outbox.count()).as("sent events are cleaned up").isZero();
        metrics.refresh();
    }

    @Test
    void logLinesReachTheCollectorWithoutPersonalData() throws Exception {
        assertThat(logExport.isRunning()).isTrue();
        LoggerFactory.getLogger("test").warn("a line for the collector");
        create("it-key", "idem-logs-0001", body("800", "TEST-CLOSED-SECRET", "FAMILY", "Confidential Person"));
        for (int i = 0; i < 50 && LOGS.stream().noneMatch(l -> l.contains("a line for the collector")); i++) {
            Thread.sleep(100);
        }
        assertThat(LOGS).anyMatch(l -> l.contains("a line for the collector"));
        assertThat(LOGS).noneMatch(l -> l.contains("Confidential") || l.contains("TEST-CLOSED-SECRET"));
    }

    @Test
    void merchantsCanSignInWithATokenInstead() throws Exception {
        String json = body("120", "DE89370400440532013000", "FAMILY", "Asha Rao");
        var token = SecurityMockMvcRequestPostProcessors.jwt().jwt(j -> j.claim("merchant_id", "merchant-it"))
                .authorities(new org.springframework.security.core.authority.SimpleGrantedAuthority("ROLE_MERCHANT"));
        String id = id(mvc.perform(post("/api/v1/payouts").with(token).header("Idempotency-Key", "idem-token-01")
                .contentType(MediaType.APPLICATION_JSON).content(json)).andExpect(status().isCreated()));
        mvc.perform(get("/api/v1/payouts/" + id).header("X-Api-Key", "it-key")).andExpect(status().isOk());
        var noRole = SecurityMockMvcRequestPostProcessors.jwt().jwt(j -> j.claim("merchant_id", "merchant-it"));
        mvc.perform(get("/api/v1/payouts/" + id).with(noRole)).andExpect(status().isUnauthorized());
        for (String blank : new String[] {" ", null}) {
            var unnamed = SecurityMockMvcRequestPostProcessors.jwt().jwt(j -> j.claims(c -> c.put("x", 1))
                    .claims(c -> {
                        if (blank != null) {
                            c.put("merchant_id", blank);
                        }
                    })).authorities(new org.springframework.security.core.authority.SimpleGrantedAuthority(
                            "ROLE_MERCHANT"));
            mvc.perform(get("/api/v1/payouts/" + id).with(unnamed)).andExpect(status().isUnauthorized());
        }
    }
}
