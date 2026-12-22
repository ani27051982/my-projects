// Author: Animesh Kumar Dubey
package com.animesh.exam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.http.HttpMethod.POST;

import com.animesh.exam.domain.AttemptExpiryJob;
import com.fasterxml.jackson.databind.JsonNode;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.stream.IntStream;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;

class ExamAndAttemptTest extends IntegrationTest {
    @Autowired AttemptExpiryJob expiryJob;

    @Test
    void draftIsForStaffOnlyAndStudentsNeverGetTheSolution() {
        JsonNode draft = post("/v1/exams", "teacher", "instructor", examBody(1)).getBody();
        String path = "/v1/exams/" + draft.get("exam_id").asText();

        assertThat(draft.get("status").asText()).isEqualTo("draft");
        assertThat(code(get(path, "s1", "student"))).isEqualTo(404);
        assertThat(get("/v1/exams", "s1", "student").getBody()).isEmpty();
        assertThat(get("/v1/exams", "teacher", "instructor").getBody()).hasSize(1);

        assertThat(post(path + "/publish", "teacher", "instructor", null).getBody().get("status").asText()).isEqualTo("published");
        assertThat(code(post(path + "/publish", "teacher", "instructor", null))).as("publish twice").isEqualTo(200);
        assertThat(get(path, "teacher", "instructor").getBody().toString()).contains("correct_option");
        assertThat(get(path, "s1", "student").getBody().toString()).contains("Pick B").doesNotContain("correct_option");
    }

    @Test
    void refusesWrongRolesMissingHeadersAndBrokenBodies() {
        assertThat(code(post("/v1/exams", "s1", "student", examBody(1)))).isEqualTo(403);
        assertThat(message(http.getForEntity("/v1/exams", JsonNode.class))).contains("X-Tenant-ID");
        assertThat(message(post("/v1/exams", "teacher", "instructor", Map.of("title", "")))).contains("questions must not be empty");
        assertThat(message(post("/v1/exams", "teacher", "instructor", List.of()))).isEqualTo("the request could not be read");
        assertThat(code(post("/v1/exams/missing/publish", "teacher", "instructor", null))).isEqualTo(404);
        assertThat(message(startWithKey("x", null))).contains("Idempotency-Key");
        assertThat(code(startWithKey("x", "short"))).isEqualTo(400);
    }

    @Test
    void savesResumesSubmitsAndMarks() {
        String examId = publishedExam(1);
        String attemptId = start(examId, "s1");
        String attempt = "/v1/attempts/" + attemptId;

        assertThat(code(save(attemptId, "s1", "mc", "B", 1))).isEqualTo(200);
        assertThat(code(save(attemptId, "s1", "mc", "B", 1))).as("same save again").isEqualTo(200);
        assertThat(code(save(attemptId, "s1", "mc", "A", 1))).as("stale save").isEqualTo(409);
        assertThat(code(save(attemptId, "s1", "mc", "C", 2))).as("not an option").isEqualTo(400);
        assertThat(code(save(attemptId, "s1", "text", "Because.", 2))).isEqualTo(200);
        assertThat(code(save(attemptId, "s2", "mc", "A", 3))).as("another student").isEqualTo(403);

        JsonNode resumed = get("/v1/exams/" + examId + "/attempts/current", "s1", "student").getBody();
        assertThat(resumed.get("attempt_id").asText()).isEqualTo(attemptId);
        assertThat(resumed.at("/answers/text").asText()).isEqualTo("Because.");
        assertThat(get(attempt + "/result", "s1", "student").getBody().get("status").asText()).isEqualTo("in_progress");

        assertThat(post(attempt + "/submit", "s1", "student", null).getBody().get("submit_reason").asText()).isEqualTo("student");
        assertThat(code(post(attempt + "/submit", "s1", "student", null))).as("submit twice").isEqualTo(200);
        assertThat(code(save(attemptId, "s1", "mc", "A", 4))).isEqualTo(409);
        assertThat(code(get("/v1/exams/" + examId + "/attempts/current", "s1", "student"))).isEqualTo(404);

        JsonNode waiting = get(attempt + "/result", "s1", "student").getBody();
        assertThat(waiting.get("status").asText()).isEqualTo("awaiting_marking");
        assertThat(waiting.path("score").isNumber()).isFalse();
        assertThat(code(mark(attempt, "mc", 1))).as("marked by the server").isEqualTo(400);
        assertThat(code(mark(attempt, "text", 6))).as("more than the question is worth").isEqualTo(400);
        assertThat(mark(attempt, "text", 4).getBody().get("score").asInt()).isEqualTo(6);
        assertThat(get(attempt + "/result", "s1", "student").getBody().get("status").asText()).isEqualTo("final");

        JsonNode forMarking = get("/v1/exams/" + examId + "/attempts", "teacher", "instructor").getBody().get(0);
        assertThat(forMarking.get("attempt_id").asText()).isEqualTo(attemptId);
        assertThat(forMarking.get("marks")).hasSize(2);
        assertThat(get("/v1/attempts", "s1", "student").getBody()).hasSize(1);
        assertThat(get("/v1/attempts", "s2", "student").getBody()).isEmpty();
    }

    @Test
    void anUnfinishedAttemptCantBeMarked() {
        assertThat(code(mark("/v1/attempts/" + start(publishedExam(1), "s1"), "text", 1))).isEqualTo(409);
    }

    @Test
    void anotherTenantFindsNothing() {
        String examId = publishedExam(1);
        String attemptId = start(examId, "s1");
        tenant = "someone-else";
        assertThat(code(get("/v1/exams/" + examId, "teacher", "instructor"))).isEqualTo(404);
        assertThat(code(get("/v1/attempts/" + attemptId, "s1", "student"))).isEqualTo(404);
        assertThat(code(mark("/v1/attempts/" + attemptId, "text", 1))).isEqualTo(404);
    }

    @Test
    void twentySavesAtOnceNeverFailWithAnythingButAConflict() throws Exception {
        String attemptId = start(publishedExam(1), "s1");
        List<Integer> codes = atOnce(20, n -> code(save(attemptId, "s1", "text", "version " + n, n + 1)));

        assertThat(codes).isSubsetOf(200, 409).contains(200);
        JsonNode stored = get("/v1/attempts/" + attemptId, "s1", "student").getBody();
        assertThat(stored.at("/answers/text").asText()).isEqualTo("version " + (stored.get("sequence").asInt() - 1));
        assertThat(events("exam.answer.saved.v1", attemptId)).as("one event for every accepted save")
                .isEqualTo(codes.stream().filter(code -> code == 200).count());
    }

    @Test
    void manyStartsAtOnceGiveOneAttempt() throws Exception {
        String examId = publishedExam(3);
        List<String> ids = atOnce(8, n -> startWithKey(examId, "browser-tab-" + n).getBody().path("attempt_id").asText());
        assertThat(ids).allMatch(id -> !id.isEmpty());
        assertThat(ids.stream().distinct()).hasSize(1);
        assertThat(events("exam.attempt.started.v1", ids.get(0))).isEqualTo(1);
    }

    @Test
    void theServerClosesAnAttemptWhenTheTimeIsOver() {
        String examId = publishedExam(1);
        put("/v1/exams/" + examId + "/accommodations/slow", "teacher", "instructor", Map.of("extra_time_percent", 50));
        String attemptId = start(examId, "s1");
        String extraTime = start(examId, "slow");
        save(attemptId, "s1", "mc", "B", 1);

        clock.advance(Duration.ofMinutes(60).plusSeconds(10));
        assertThat(code(save(attemptId, "s1", "mc", "A", 2))).isEqualTo(409);
        expiryJob.closeExpiredAttempts();

        JsonNode closed = get("/v1/attempts/" + attemptId, "s1", "student").getBody();
        assertThat(closed.get("submit_reason").asText()).isEqualTo("time_expired");
        assertThat(closed.at("/answers/mc").asText()).as("saved work is kept").isEqualTo("B");
        assertThat(get("/v1/attempts/" + extraTime, "slow", "student").getBody().get("status").asText()).isEqualTo("in_progress");
        assertThat(code(startWithKey(examId, "one-more-try"))).as("no attempts left").isEqualTo(409);
    }

    @Test
    void accommodationsAreListedAndChecked() {
        String path = "/v1/exams/" + publishedExam(1) + "/accommodations";
        assertThat(put(path + "/s1", "teacher", "instructor", Map.of("extra_time_percent", 25, "disabled_signals", List.of("camera")))
                .getBody().at("/disabled_signals/0").asText()).isEqualTo("camera");
        assertThat(code(put(path + "/s1", "teacher", "instructor",
                Map.of("extra_time_percent", 0, "disabled_signals", List.of("browser"))))).isEqualTo(400);
        assertThat(get(path, "teacher", "instructor").getBody()).hasSize(1);
        assertThat(code(get("/v1/exams/missing/accommodations", "teacher", "instructor"))).isEqualTo(404);
    }

    @Test
    void healthAndMetricsAnswer() {
        assertThat(http.getForEntity("/actuator/health/readiness", String.class).getStatusCode().value()).isEqualTo(200);
        get("/v1/exams", "s1", "student");
        await().atMost(Duration.ofSeconds(20)).untilAsserted(() -> assertThat(http.getForEntity("/actuator/prometheus", String.class)
                .getBody()).contains("exam_outbox_waiting", "http_server_requests_seconds_bucket"));
    }

    private ResponseEntity<JsonNode> startWithKey(String examId, String key) {
        HttpHeaders headers = headers(tenant, "s1", "student");
        headers.remove("Idempotency-Key");
        if (key != null) headers.set("Idempotency-Key", key);
        return http.exchange("/v1/exams/" + examId + "/attempts", POST, new HttpEntity<>(headers), JsonNode.class);
    }

    private ResponseEntity<JsonNode> mark(String attempt, String question, int points) {
        return put(attempt + "/marks", "teacher", "instructor", Map.of("question_id", question, "points", points, "comment", "ok"));
    }

    private long events(String topic, String aggregateId) {
        return mongo.count(Query.query(Criteria.where("topic").is(topic).and("aggregate_id").is(aggregateId)), "outbox_events");
    }

    private static int code(ResponseEntity<?> response) { return response.getStatusCode().value(); }

    private static String message(ResponseEntity<JsonNode> refused) {
        assertThat(code(refused)).isEqualTo(400);
        return refused.getBody().at("/error/message").asText();
    }

    private interface Numbered<T> { T run(int number) throws Exception; }

    private static <T> List<T> atOnce(int count, Numbered<T> work) throws Exception {
        try (ExecutorService pool = Executors.newFixedThreadPool(count)) {
            List<Callable<T>> calls = IntStream.range(0, count).<Callable<T>>mapToObj(n -> () -> work.run(n)).toList();
            return pool.invokeAll(calls).stream().map(result -> {
                try {
                    return result.get();
                } catch (Exception error) {
                    throw new AssertionError(error);
                }
            }).toList();
        }
    }
}
