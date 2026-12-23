// Author: Animesh Kumar Dubey
package com.animesh.exam;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.micrometer.metrics.test.autoconfigure.AutoConfigureMetrics;
import org.springframework.boot.micrometer.tracing.test.autoconfigure.AutoConfigureTracing;
import org.springframework.boot.resttestclient.autoconfigure.AutoConfigureTestRestTemplate;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.resttestclient.TestRestTemplate;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.context.annotation.Primary;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import org.springframework.kafka.test.context.EmbeddedKafka;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.mongodb.MongoDBContainer;
import tools.jackson.databind.JsonNode;

/**
 * The whole service against a real MongoDB replica set and a real Kafka broker, called over HTTP.
 * Every test uses a tenant of its own, so the tests share one running service without seeing each other.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {"outbox.poll-delay=100", "spring.kafka.bootstrap-servers=${spring.embedded.kafka.brokers}"})
@AutoConfigureMetrics
@AutoConfigureTracing
@AutoConfigureTestRestTemplate
@ActiveProfiles("local")
@EmbeddedKafka(partitions = 1, topics = {"proctor.signal.generated.v1", "proctor.signal.generated.v1.dlq",
        "proctor.features.v1", "review.case.opened.v1"})
@Import(IntegrationTest.TestClock.class)
abstract class IntegrationTest {
    private static final MongoDBContainer MONGO = new MongoDBContainer("mongo:8.0").withReplicaSet();
    private static final HttpServer AI_SERVICE = startAiService();

    static {
        MONGO.start();
    }

    @Autowired TestRestTemplate http;
    @Autowired MongoTemplate mongo;
    @Autowired AdjustableClock clock;
    String tenant;

    @DynamicPropertySource
    static void addresses(DynamicPropertyRegistry properties) {
        properties.add("spring.mongodb.uri", () -> MONGO.getReplicaSetUrl("exam_test"));
        properties.add("exam.ai-service.url", () -> "http://localhost:" + AI_SERVICE.getAddress().getPort());
    }

    @BeforeEach
    void newTenant() { tenant = "tenant-" + UUID.randomUUID(); }

    ResponseEntity<JsonNode> call(HttpMethod method, String path, String user, String role, Object body) {
        return http.exchange(path, method, new HttpEntity<>(body, headers(tenant, user, role)), JsonNode.class);
    }

    ResponseEntity<JsonNode> get(String path, String user, String role) { return call(HttpMethod.GET, path, user, role, null); }

    ResponseEntity<JsonNode> post(String path, String user, String role, Object body) { return call(HttpMethod.POST, path, user, role, body); }

    ResponseEntity<JsonNode> put(String path, String user, String role, Object body) { return call(HttpMethod.PUT, path, user, role, body); }

    static HttpHeaders headers(String tenant, String user, String role) {
        HttpHeaders headers = new HttpHeaders();
        headers.set("X-Tenant-ID", tenant);
        headers.set("X-User-ID", user);
        headers.set("X-User-Role", role);
        headers.set("Idempotency-Key", "key-of-" + user);
        return headers;
    }

    /** A published, proctored exam of 60 minutes with one choice (2 points) and one text question (5 points). */
    String publishedExam(int maxAttempts) {
        String examId = post("/v1/exams", "teacher", "instructor", examBody(maxAttempts)).getBody().get("exam_id").asString();
        post("/v1/exams/" + examId + "/publish", "teacher", "instructor", null);
        return examId;
    }

    static Map<String, Object> examBody(int maxAttempts) {
        return Map.of("title", "Databases", "duration_minutes", 60, "max_attempts", maxAttempts, "proctored", true,
                "questions", List.of(
                        Map.of("id", "mc", "prompt", "Pick B", "type", "multiple_choice", "options", List.of("A", "B"),
                                "points", 2, "correct_option", "B"),
                        Map.of("id", "text", "prompt", "Explain", "type", "short_text", "points", 5)));
    }

    String start(String examId, String student) {
        return post("/v1/exams/" + examId + "/attempts", student, "student", null).getBody().get("attempt_id").asString();
    }

    ResponseEntity<JsonNode> save(String attemptId, String student, String question, Object answer, long sequence) {
        return put("/v1/attempts/" + attemptId + "/answers", student, "student",
                Map.of("question_id", question, "answer", answer, "sequence", sequence));
    }

    /** Stands in for the AI service: one passage, or an error for the question "break". */
    private static HttpServer startAiService() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("localhost", 0), 0);
            server.createContext("/v1/policies/search", exchange -> {
                boolean broken = exchange.getRequestURI().getQuery().contains("q=break");
                byte[] body = """
                        {"passages": [{"document_id": "exam-conduct", "title": "Exam conduct", "section": "Other people",
                        "excerpt": "Work alone.", "score": 0.9}]}""".getBytes(StandardCharsets.UTF_8);
                exchange.getResponseHeaders().add("Content-Type", "application/json");
                exchange.sendResponseHeaders(broken ? 500 : 200, body.length);
                exchange.getResponseBody().write(body);
                exchange.close();
            });
            server.start();
            return server;
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

    @TestConfiguration
    static class TestClock {
        @Bean
        @Primary
        AdjustableClock adjustableClock() { return new AdjustableClock(); }
    }
}
