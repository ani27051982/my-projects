// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.failure;

import static dev.animesh.crewops.ops.support.Users.controller;
import static dev.animesh.crewops.ops.support.Users.user;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.time.Duration;

import org.apache.kafka.clients.admin.NewTopic;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Bean;
import org.springframework.dao.DataAccessException;
import org.springframework.http.MediaType;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.kafka.config.TopicBuilder;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.MvcResult;
import org.testcontainers.Testcontainers;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.Network;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.postgresql.PostgreSQLContainer;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.FailureLab;
import dev.animesh.crewops.common.testing.FailureLab.Link;
import dev.animesh.crewops.ops.client.RosterStandIn;
import dev.animesh.crewops.ops.client.RosterStandIn.Reply;
import dev.animesh.crewops.ops.config.AppConfig;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.TopicProbe;

/**
 * crew-ops-api with its dependencies behind Toxiproxy: PostgreSQL, Kafka and roster-service are cut
 * off or slowed while the service runs, and every answer must still come quickly and recover.
 */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
class CrewOpsApiFailureIT {

    static final Network NETWORK = Network.newNetwork();
    static final RosterStandIn ROSTER = standIn();
    static final FailureLab LAB;
    static Link postgresLink;
    static Link kafkaLink;
    static Link rosterLink;
    static PostgreSQLContainer postgres;
    static KafkaContainer kafka;
    static GenericContainer<?> redis;

    static {
        // Toxiproxy reaches the roster stand-in on this machine through host.testcontainers.internal.
        Testcontainers.exposeHostPorts(ROSTER.port());
        LAB = FailureLab.startOrNull(NETWORK);
        if (LAB != null) {
            postgresLink = LAB.link("postgres", "postgres:5432");
            kafkaLink = LAB.link("kafka", "kafka:19092");
            rosterLink = LAB.link("roster", "host.testcontainers.internal:" + ROSTER.port());
            postgres = new PostgreSQLContainer("postgres:17-alpine").withNetwork(NETWORK).withNetworkAliases("postgres")
                    .withDatabaseName("crewops").withUsername("crewops").withPassword("crewops");
            // A second listener that Kafka advertises as the proxy's address, so clients stay behind the proxy.
            kafka = new KafkaContainer("apache/kafka:3.9.1").withNetwork(NETWORK)
                    .withListener("kafka:19092", kafkaLink::hostAndPort);
            redis = new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);
            postgres.start();
            IntegrationTestBase.ruleSetTable(postgres);
            kafka.start();
            redis.start();
        }
    }

    private static final JwtRequestPostProcessor RITA = user("rules-rita", "rules-owner");
    private static final JwtRequestPostProcessor RAJ = user("rules-raj", "rules-owner");

    @TestConfiguration(proxyBeanMethods = false)
    static class Topics_ {
        @Bean
        KafkaAdmin.NewTopics failureTopics() {
            return new KafkaAdmin.NewTopics(topic(Topics.RISK_ITEMS), topic(Topics.RECOVERY_REQUESTED),
                    topic(Topics.RECOVERY_OPTIONS), topic(Topics.RULES_CHANGED), topic(Topics.BRIEFING_READY));
        }

        private static NewTopic topic(String name) {
            return TopicBuilder.name(name).partitions(1).replicas(1).build();
        }
    }

    @DynamicPropertySource
    static void props(DynamicPropertyRegistry r) {
        r.add("spring.datasource.url", () -> "jdbc:postgresql://" + postgresLink.hostAndPort() + "/crewops");
        r.add("spring.datasource.username", () -> "crewops");
        r.add("spring.datasource.password", () -> "crewops");
        r.add("spring.datasource.hikari.connection-timeout", () -> "1000");
        r.add("spring.kafka.bootstrap-servers", kafkaLink::hostAndPort);
        r.add("spring.kafka.producer.properties.max.block.ms", () -> "2000");
        r.add("spring.kafka.producer.properties.request.timeout.ms", () -> "1000");
        r.add("spring.kafka.producer.properties.delivery.timeout.ms", () -> "3000");
        r.add("spring.data.redis.host", redis::getHost);
        r.add("spring.data.redis.port", () -> redis.getMappedPort(6379));
        r.add("crewops.ops.outbox.send-timeout", () -> "2s");
        r.add("crewops.ops.roster-base-url", () -> "http://" + rosterLink.hostAndPort());
        r.add("crewops.ops.roster-auth.mode", () -> "SERVICE_TOKEN");
        r.add("resilience4j.timelimiter.instances.roster-service.timeout-duration", () -> "500ms");
        r.add("resilience4j.retry.instances.roster-service.max-attempts", () -> "2");
        r.add("resilience4j.circuitbreaker.instances.roster-service.sliding-window-size", () -> "4");
        r.add("resilience4j.circuitbreaker.instances.roster-service.minimum-number-of-calls", () -> "4");
        r.add("resilience4j.circuitbreaker.instances.roster-service.wait-duration-in-open-state", () -> "60s");
    }

    @Autowired
    MockMvc mvc;

    @Autowired
    JdbcClient jdbc;

    @Autowired
    KafkaTemplate<String, String> kafkaTemplate;

    @Autowired
    CircuitBreakerRegistry breakers;

    @BeforeAll
    static void requireToxiproxy() {
        FailureLab.assumeRunning(LAB);
        ROSTER.on("/rosters/version", n -> Reply.ok("{\"version\": 118}"));
    }

    @AfterEach
    void restoreLinks() {
        postgresLink.restore();
        kafkaLink.restore();
        rosterLink.restore();
        breakers.getAllCircuitBreakers().forEach(CircuitBreaker::reset);
    }

    @AfterAll
    static void stop() {
        ROSTER.close();
        if (LAB != null) {
            LAB.close();
            kafka.close();
            postgres.close();
            redis.close();
        }
        NETWORK.close();
    }

    @Test
    void postgresCutOffAnswers503FastTakesReadinessDownAndRecovers() throws Exception {
        mvc.perform(get("/api/v1/scenarios").with(viewer())).andExpect(status().isOk());

        postgresLink.cut();
        long start = System.nanoTime();
        mvc.perform(get("/api/v1/scenarios").with(viewer()))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().exists("Retry-After"));
        assertThat(Duration.ofNanos(System.nanoTime() - start)).as("fails fast, does not hang")
                .isLessThan(Duration.ofSeconds(5));
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isServiceUnavailable());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());

        postgresLink.restore();
        FailureLab.await(Duration.ofSeconds(30), () -> statusOf(get("/actuator/health/readiness")) == 200,
                "readiness back UP");
        mvc.perform(get("/api/v1/scenarios").with(viewer())).andExpect(status().isOk());
    }

    @Test
    void plansThatArriveDuringALongPostgresOutageAreStoredAfterIt() throws Exception {
        String body = mvc.perform(openScenario("cl-pg-cut")).andExpect(status().isCreated())
                .andReturn().getResponse().getContentAsString();
        String id = EventJson.mapper().readTree(body).get("scenario_id").asString();

        postgresLink.cut();
        kafkaTemplate.send(Topics.RECOVERY_OPTIONS, id, """
                {"event_id": "e-1", "occurred_at": "2026-03-02T12:00:00Z", "scenario_id": "%s", "roster_version": 118,
                 "status": "OPTIMAL", "options": [{"option_id": "%s-opt1", "rank": 1, "cost": 1, "robustness": 1,
                 "changes": []}]}""".formatted(id, id)).get();
        // Longer than ten tries of one second each, after which Spring Kafka would skip the event.
        Thread.sleep(16_000);
        postgresLink.restore();

        FailureLab.await(Duration.ofSeconds(60), () -> ready(id), "the plans are stored");
    }

    private boolean ready(String scenarioId) {
        try {
            return "OPTIONS_READY".equals(jdbc.sql("SELECT status FROM ops.scenario WHERE scenario_id = ?")
                    .param(scenarioId).query(String.class).single());
        } catch (DataAccessException e) {
            return false;
        }
    }

    @Test
    void kafkaCutOffApprovalsSucceedAndTheEventsWaitInTheOutboxUntilKafkaReturns() throws Exception {
        try (TopicProbe probe = new TopicProbe(kafka.getBootstrapServers(), Topics.RULES_CHANGED)) {
            jdbc.sql("INSERT INTO roster.duty_rule_set (rule_set_id, version, body) VALUES ('faa-part117-simplified', 12, '{}')")
                    .update();
            kafkaLink.cut();
            String subject = "faa-part117-simplified:12";
            String body = mvc.perform(post("/api/v1/change-requests").with(RITA).contentType(MediaType.APPLICATION_JSON)
                            .content("{\"kind\": \"RULE_SET\", \"subject\": \"%s\"}".formatted(subject)))
                    .andExpect(status().isCreated()).andReturn().getResponse().getContentAsString();
            String id = EventJson.mapper().readTree(body).get("request_id").asString();

            long start = System.nanoTime();
            mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(RAJ)).andExpect(status().isOk());
            mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                            .content("{\"cluster_id\": \"cl-kafka-cut\", \"crew_ids\": [\"C-041\"]}"))
                    .andExpect(status().isCreated());
            assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofSeconds(5));

            // The relay keeps failing while the link is cut: both events stay unsent.
            Thread.sleep(3000);
            assertThat(unsent()).isEqualTo(2);

            kafkaLink.restore();
            FailureLab.await(Duration.ofSeconds(60), () -> unsent() == 0, "outbox drained after Kafka returned");
            assertThat(probe.await(1, v -> v.contains("rules-raj"))).isNotEmpty();
        }
    }

    @Test
    void aSlowRosterServiceIsCutShortByTheTimeLimiterThenTheBreakerAnswersAtOnce() throws Exception {
        rosterLink.latency(Duration.ofSeconds(3));
        int before = ROSTER.hits("/rosters/version");

        // Two tries of 500 ms plus a 200 ms back-off: well under the 3 s the roster now takes.
        for (int i = 0; i < 2; i++) {
            long start = System.nanoTime();
            int status = statusOf(openScenario("cl-slow-" + i));
            assertThat(status).isEqualTo(502);
            assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofMillis(2500));
        }
        assertThat(breakers.circuitBreaker(AppConfig.ROSTER).getState()).isEqualTo(CircuitBreaker.State.OPEN);

        int hits = ROSTER.hits("/rosters/version");
        long start = System.nanoTime();
        MvcResult fallback = mvc.perform(openScenario("cl-slow-open")).andReturn();
        assertThat(fallback.getResponse().getStatus()).isEqualTo(503);
        assertThat(fallback.getResponse().getHeader("Retry-After")).isEqualTo("10");
        assertThat(Duration.ofNanos(System.nanoTime() - start)).as("open breaker answers without calling")
                .isLessThan(Duration.ofMillis(500));
        Thread.sleep(500);
        assertThat(ROSTER.hits("/rosters/version")).isEqualTo(hits).isGreaterThan(before);
    }

    private org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder openScenario(String cluster) {
        return post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                .content("{\"cluster_id\": \"%s\", \"crew_ids\": [\"C-041\"]}".formatted(cluster));
    }

    private int statusOf(org.springframework.test.web.servlet.RequestBuilder request) {
        try {
            return mvc.perform(request).andReturn().getResponse().getStatus();
        } catch (Exception e) {
            return -1;
        }
    }

    private long unsent() {
        return jdbc.sql("SELECT count(*) FROM ops.outbox_event WHERE sent_at IS NULL").query(Long.class).single();
    }

    private static RosterStandIn standIn() {
        try {
            return new RosterStandIn();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
