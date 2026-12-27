// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.failure;

import static dev.animesh.crewops.roster.support.Requests.scheduler;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Duration;
import java.time.Instant;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.core.io.ClassPathResource;
import org.springframework.dao.DataAccessException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.Network;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.postgresql.PostgreSQLContainer;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.common.testing.FailureLab;
import dev.animesh.crewops.common.testing.FailureLab.Link;
import dev.animesh.crewops.roster.support.RosterFixture;
import dev.animesh.crewops.roster.support.TestTopics;

/** roster-service with PostgreSQL behind Toxiproxy: cut the link, expect fast 503s, then recovery. */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@Import(TestTopics.class)
class RosterServiceFailureIT {

    static final Network NETWORK = Network.newNetwork();
    static final FailureLab LAB = FailureLab.startOrNull(NETWORK);
    static Link postgresLink;
    static PostgreSQLContainer postgres;
    static KafkaContainer kafka;
    static GenericContainer<?> redis;

    static {
        if (LAB != null) {
            postgresLink = LAB.link("postgres", "postgres:5432");
            postgres = new PostgreSQLContainer("postgres:17-alpine").withNetwork(NETWORK).withNetworkAliases("postgres")
                    .withDatabaseName("crewops").withUsername("crewops").withPassword("crewops");
            kafka = new KafkaContainer("apache/kafka:3.9.1");
            redis = new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);
            postgres.start();
            kafka.start();
            redis.start();
            network();
        }
    }

    @DynamicPropertySource
    static void props(DynamicPropertyRegistry r) {
        r.add("spring.datasource.url", () -> "jdbc:postgresql://" + postgresLink.hostAndPort() + "/crewops");
        r.add("spring.datasource.username", () -> "crewops");
        r.add("spring.datasource.password", () -> "crewops");
        r.add("spring.datasource.hikari.connection-timeout", () -> "1000");
        r.add("spring.kafka.bootstrap-servers", kafka::getBootstrapServers);
        r.add("spring.data.redis.host", redis::getHost);
        r.add("spring.data.redis.port", () -> redis.getMappedPort(6379));
    }

    @Autowired
    MockMvc mvc;

    @Autowired
    RosterFixture fixture;

    @Autowired
    KafkaTemplate<String, String> kafkaTemplate;

    @BeforeAll
    static void requireToxiproxy() {
        FailureLab.assumeRunning(LAB);
    }

    @BeforeEach
    void data() {
        fixture.reset();
    }

    @AfterEach
    void restore() {
        postgresLink.restore();
    }

    @AfterAll
    static void stop() {
        if (LAB != null) {
            LAB.close();
            postgres.close();
            kafka.close();
            redis.close();
        }
        NETWORK.close();
    }

    @Test
    void postgresCutOffAnswers503FastTakesReadinessDownAndRecovers() throws Exception {
        mvc.perform(get("/rosters/version").with(scheduler())).andExpect(status().isOk())
                .andExpect(jsonPath("$.version").value(RosterFixture.VERSION));

        postgresLink.cut();
        long start = System.nanoTime();
        mvc.perform(get("/rosters/version").with(scheduler()))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().string("Retry-After", "5"));
        assertThat(Duration.ofNanos(System.nanoTime() - start)).as("fails fast, does not hang")
                .isLessThan(Duration.ofSeconds(5));
        mvc.perform(get("/actuator/health/readiness")).andExpect(status().isServiceUnavailable());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());

        postgresLink.restore();
        FailureLab.await(Duration.ofSeconds(30), this::ready, "readiness back UP");
        mvc.perform(get("/rosters/version").with(scheduler())).andExpect(status().isOk());
    }

    @Test
    void anApprovedRuleSetIsStillActivatedAfterALongPostgresOutage() throws Exception {
        String second = ContractFiles.read(ContractFiles.rulesFile()).replace("\"version\": 1", "\"version\": 2");
        fixture.ruleSet(second, false);

        postgresLink.cut();
        kafkaTemplate.send(Topics.RULES_CHANGED, "faa-part117-simplified", EventJson.write(
                new RulesChanged("e-out", Instant.now(), "faa-part117-simplified", 2, "rules-rita"))).get();
        // Longer than ten tries of one second each, after which Spring Kafka would skip the event.
        Thread.sleep(16_000);
        postgresLink.restore();

        FailureLab.await(Duration.ofSeconds(60), () -> active() == 2, "rule set 2 activated");
    }

    private long active() {
        try {
            return fixture.count("SELECT coalesce(max(version), 0) FROM roster.duty_rule_set WHERE active");
        } catch (DataAccessException e) {
            return -1;
        }
    }

    private boolean ready() {
        try {
            return mvc.perform(get("/actuator/health/readiness")).andReturn().getResponse().getStatus() == 200;
        } catch (Exception e) {
            return false;
        }
    }

    private static void network() {
        try (Connection c = DriverManager.getConnection(postgres.getJdbcUrl(), "crewops", "crewops");
             Statement s = c.createStatement()) {
            s.execute(new ClassPathResource("sql/network.sql").getContentAsString(StandardCharsets.UTF_8));
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        } catch (IOException e) {
            throw new UncheckedIOException(e);
        }
    }
}
