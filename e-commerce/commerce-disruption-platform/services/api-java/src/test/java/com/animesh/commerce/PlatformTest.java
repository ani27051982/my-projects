// Author: Animesh Kumar Dubey
package com.animesh.commerce;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;

import com.animesh.commerce.security.SecurityTestAccess;
import com.sun.net.httpserver.HttpServer;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.sql.Statement;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import java.util.function.Function;
import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.context.annotation.Primary;
import org.springframework.http.MediaType;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.test.EmbeddedKafkaBroker;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.kafka.test.utils.KafkaTestUtils;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

/**
 * The whole application on a real PostgreSQL and a real Kafka, with a stand-in for Keycloak's token
 * endpoint and for the agent service. Timers are off, so each test runs the background work itself.
 */
@SpringBootTest(properties = {
        "commerce.events.enabled=true",
        "commerce.events.retry-interval-ms=50",
        "spring.datasource.hikari.connection-timeout=1000",
        "commerce.schedules.enabled=false",
        "commerce.investigations.stream-poll=PT0.05S",
        "commerce.agent.triage.timeout=PT1S",
        "commerce.agent.knowledge.timeout=PT1S",
        // Nothing listens here: Redis is only a shortcut, and the tests prove that it may be away.
        "spring.data.redis.url=redis://127.0.0.1:1",
        "spring.kafka.bootstrap-servers=${spring.embedded.kafka.brokers}"})
@EmbeddedKafka(partitions = 3)
@Import(PlatformTest.TestClock.class)
public abstract class PlatformTest {
    protected static final ObjectMapper JSON = JsonMapper.builder().build();
    private static final EmbeddedPostgres POSTGRES = startPostgres();
    /** Requests the stand-in agent service received, as "path body". */
    protected static final List<String> AGENT_CALLS = new CopyOnWriteArrayList<>();
    /** Answers per path; a number is a status without a body. */
    protected static final Map<String, Function<JsonNode, Object>> AGENT = new ConcurrentHashMap<>();
    private static final HttpServer SERVER = startAgent();

    @Autowired protected WebApplicationContext context;
    @Autowired protected KafkaTemplate<String, String> kafka;
    @Autowired protected EmbeddedKafkaBroker broker;
    @Autowired protected MovableClock clock;
    protected MockMvc mvc;

    private static EmbeddedPostgres startPostgres() {
        try {
            return EmbeddedPostgres.start();
        } catch (IOException error) {
            throw new IllegalStateException("Embedded PostgreSQL did not start", error);
        }
    }

    private static HttpServer startAgent() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
            server.createContext("/", exchange -> {
                String path = exchange.getRequestURI().getPath();
                String body = new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
                Object answer;
                if (path.equals("/token")) {
                    answer = Map.of("access_token", "service-token", "token_type", "Bearer", "expires_in", 300);
                } else if (!"Bearer service-token".equals(exchange.getRequestHeaders().getFirst("Authorization"))) {
                    answer = 401;
                } else {
                    AGENT_CALLS.add(path.substring(path.lastIndexOf('/') + 1) + " " + body);
                    answer = AGENT.getOrDefault(path.substring(path.lastIndexOf('/') + 1), any -> 503)
                            .apply(JSON.readTree(body));
                }
                byte[] bytes = answer instanceof Integer ? new byte[0] : JSON.writeValueAsBytes(answer);
                exchange.getResponseHeaders().add("Content-Type", "application/json");
                exchange.sendResponseHeaders(answer instanceof Integer status ? status : 200,
                        bytes.length == 0 ? -1 : bytes.length);
                if (bytes.length > 0) exchange.getResponseBody().write(bytes);
                exchange.close();
            });
            server.start();
            return server;
        } catch (IOException error) {
            throw new IllegalStateException(error);
        }
    }

    /** Closes the database for everybody, open connections included, or opens it again. */
    protected static void databaseAway(boolean away) throws SQLException {
        try (Connection admin = POSTGRES.getDatabase("postgres", "template1").getConnection();
             Statement sql = admin.createStatement()) {
            sql.execute("ALTER DATABASE postgres ALLOW_CONNECTIONS " + !away);
            if (away) sql.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'postgres'");
        }
    }

    @DynamicPropertySource
    static void platform(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl("postgres", "postgres"));
        registry.add("spring.datasource.username", () -> "postgres");
        registry.add("spring.datasource.password", () -> "postgres");
        String agent = "http://127.0.0.1:" + SERVER.getAddress().getPort();
        registry.add("commerce.agent.base-url", () -> agent);
        registry.add("spring.security.oauth2.client.provider.keycloak.token-uri", () -> agent + "/token");
    }

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
        AGENT.clear();
        AGENT_CALLS.clear();
        clock.reset();
    }

    protected static RequestPostProcessor as(String subject, String tenant, String... roles) {
        return jwt().jwt(token -> {
            token.subject(subject).claim("realm_access", Map.of("roles", List.of(roles)));
            if (tenant != null) token.claim("tenant_id", tenant);
        }).authorities(SecurityTestAccess::authorities);
    }

    protected static RequestPostProcessor analyst(String tenant) {
        return as("analyst-1", tenant, "OPS_ANALYST");
    }

    protected static RequestPostProcessor approver(String tenant) {
        return as("approver-1", tenant, "APPROVER");
    }

    protected ResultActions get(String path, RequestPostProcessor who) throws Exception {
        return mvc.perform(MockMvcRequestBuilders.get(path).with(who));
    }

    protected ResultActions post(String path, Object body, RequestPostProcessor who, String... headers) throws Exception {
        MockHttpServletRequestBuilder request = MockMvcRequestBuilders.post(path).with(who)
                .contentType(MediaType.APPLICATION_JSON)
                .content(body instanceof String text ? text : JSON.writeValueAsString(body));
        for (int i = 0; i < headers.length; i += 2) request.header(headers[i], headers[i + 1]);
        return mvc.perform(request);
    }

    protected static JsonNode json(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString());
    }

    protected String newCase(String tenant, String summary) throws Exception {
        return json(post("/api/v1/cases", Map.of("disruptionType", "carrier_outage", "summary", summary),
                analyst(tenant))).get("id").asString();
    }

    /** Reads a topic from its start until a record matches. */
    protected ConsumerRecord<String, String> find(String topic, java.util.function.Predicate<String> wanted) {
        Map<String, Object> settings = KafkaTestUtils.consumerProps(broker, "test-" + System.nanoTime(), false);
        settings.put("auto.offset.reset", "earliest");
        try (Consumer<String, String> consumer = new DefaultKafkaConsumerFactory<>(settings, new StringDeserializer(),
                new StringDeserializer()).createConsumer()) {
            consumer.subscribe(List.of(topic));
            long end = System.nanoTime() + Duration.ofSeconds(30).toNanos();
            while (System.nanoTime() < end) {
                for (ConsumerRecord<String, String> found : consumer.poll(Duration.ofMillis(200))) {
                    if (found.value() != null && wanted.test(found.value())) return found;
                }
            }
        }
        throw new AssertionError("No matching record on " + topic);
    }

    public interface Condition {
        boolean met() throws Exception;
    }

    protected static void await(Condition condition) throws Exception {
        for (int i = 0; i < 300; i++) {
            if (condition.met()) return;
            Thread.sleep(100);
        }
        throw new AssertionError("Did not happen within 30 seconds");
    }

    @TestConfiguration
    static class TestClock {
        @Bean
        @Primary
        MovableClock testClock() {
            return new MovableClock();
        }
    }

    /** The real time, moved forward by a test. */
    public static class MovableClock extends Clock {
        private volatile Duration ahead = Duration.ZERO;

        public void forward(Duration by) {
            ahead = ahead.plus(by);
        }

        void reset() {
            ahead = Duration.ZERO;
        }

        @Override
        public Instant instant() {
            return Instant.now().plus(ahead);
        }

        @Override
        public ZoneId getZone() {
            return ZoneOffset.UTC;
        }

        @Override
        public Clock withZone(ZoneId zone) {
            return this;
        }
    }
}
