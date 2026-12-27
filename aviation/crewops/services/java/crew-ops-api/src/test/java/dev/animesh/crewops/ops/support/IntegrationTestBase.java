// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;

import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.kafka.KafkaContainer;
import org.testcontainers.postgresql.PostgreSQLContainer;

/** Shared containers and one cached Spring context for every integration test of crew-ops-api. */
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@Import(TestBeans.class)
public abstract class IntegrationTestBase {

    @ServiceConnection
    protected static final PostgreSQLContainer POSTGRES = new PostgreSQLContainer("postgres:17-alpine")
            .withDatabaseName("crewops").withUsername("crewops").withPassword("crewops");

    @ServiceConnection
    protected static final KafkaContainer KAFKA = new KafkaContainer("apache/kafka:3.9.1");

    @ServiceConnection(name = "redis")
    protected static final GenericContainer<?> REDIS = new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);

    static {
        POSTGRES.start();
        ruleSetTable(POSTGRES);
        KAFKA.start();
        REDIS.start();
    }

    @Autowired
    protected MockMvc mvc;

    @Autowired
    protected JdbcClient jdbc;

    @Autowired
    protected StringRedisTemplate redis;

    @Autowired
    protected KafkaTemplate<String, String> kafka;

    @Autowired
    protected FakeRosterGateway roster;

    @Autowired
    protected RecordingMlflow mlflow;

    @BeforeEach
    void resetState() {
        jdbc.sql("TRUNCATE ops.decision, ops.recovery_option, ops.scenario, ops.audit_event, ops.change_request,"
                + " ops.outbox_event")
                .update();
        jdbc.sql("""
                INSERT INTO roster.duty_rule_set (rule_set_id, version, body) VALUES ('faa-part117-simplified', 2, '{}')
                ON CONFLICT DO NOTHING""").update();
        redis.getConnectionFactory().getConnection().serverCommands().flushAll();
        roster.reset();
        mlflow.calls.clear();
        mlflow.fail = false;
        mlflow.refuse = false;
    }

    /** roster-service owns this table (contracts/database.sql); crew-ops-api only reads it. */
    public static void ruleSetTable(PostgreSQLContainer postgres) {
        try (Connection c = DriverManager.getConnection(postgres.getJdbcUrl(), postgres.getUsername(),
                postgres.getPassword()); Statement s = c.createStatement()) {
            s.execute("""
                    CREATE SCHEMA roster;
                    CREATE TABLE roster.duty_rule_set (rule_set_id TEXT NOT NULL, version INTEGER NOT NULL,
                      body JSONB NOT NULL, active BOOLEAN NOT NULL DEFAULT FALSE, PRIMARY KEY (rule_set_id, version))""");
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
    }

    protected long count(String sql, Object... params) {
        return jdbc.sql(sql).params(params).query(Long.class).single();
    }

    protected void publish(String topic, String key, String json) throws Exception {
        kafka.send(topic, key, json).get();
    }
}
