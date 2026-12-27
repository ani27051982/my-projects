// Author: Animesh Kumar Dubey
package com.animesh.exam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.within;
import static org.awaitility.Awaitility.await;
import static org.springframework.http.HttpMethod.POST;

import com.animesh.exam.domain.AccommodationDocument;
import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.AttemptExpiryJob;
import com.animesh.exam.domain.AttemptService;
import java.time.Duration;
import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.stream.Collectors;
import java.util.stream.IntStream;
import org.bson.Document;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.ApplicationListener;
import org.springframework.context.event.ApplicationEventMulticaster;
import org.springframework.data.mongodb.core.mapping.event.AfterSaveEvent;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.http.HttpEntity;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.ResponseEntity;
import tools.jackson.databind.JsonNode;

class ExamAndAttemptTest extends IntegrationTest {
    @Autowired AttemptExpiryJob expiryJob;
    @Autowired AttemptService attempts;
    @Autowired ApplicationEventMulticaster events;

    @Test
    void draftIsForStaffOnlyAndStudentsNeverGetTheSolution() {
        JsonNode draft = post("/v1/exams", "teacher", "instructor", examBody(1)).getBody();
        String path = "/v1/exams/" + draft.get("exam_id").asString();

        assertThat(draft.get("status").asString()).isEqualTo("draft");
        assertThat(code(get(path, "s1", "student"))).isEqualTo(404);
        assertThat(get("/v1/exams", "s1", "student").getBody()).isEmpty();
        assertThat(get("/v1/exams", "teacher", "instructor").getBody()).hasSize(1);

        assertThat(post(path + "/publish", "teacher", "instructor", null).getBody().get("status").asString()).isEqualTo("published");
        assertThat(code(post(path + "/publish", "teacher", "instructor", null))).as("publish twice").isEqualTo(200);
        assertThat(get(path, "teacher", "instructor").getBody().toString()).contains("correct_option");
        JsonNode forStudent = get(path, "s1", "student").getBody();
        assertThat(forStudent.get("question_count").asInt()).isEqualTo(2);
        assertThat(forStudent.get("questions")).as("not before the attempt has started").isEmpty();
        JsonNode attempt = post(path + "/attempts", "s1", "student", null).getBody();
        assertThat(attempt.toString()).contains("Pick B").doesNotContain("correct_option");
    }

    @Test
    void refusesWrongRolesMissingHeadersAndBrokenBodies() {
        assertThat(code(post("/v1/exams", "s1", "student", examBody(1)))).isEqualTo(403);
        assertThat(message(http.getForEntity("/v1/exams", JsonNode.class))).contains("X-Tenant-ID");
        assertThat(message(post("/v1/exams", "teacher", "instructor", Map.of("title", "")))).contains("title must not be blank");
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
        assertThat(resumed.get("attempt_id").asString()).isEqualTo(attemptId);
        assertThat(resumed.at("/answers/text").asString()).isEqualTo("Because.");
        assertThat(get(attempt + "/result", "s1", "student").getBody().get("status").asString()).isEqualTo("in_progress");

        assertThat(post(attempt + "/submit", "s1", "student", null).getBody().get("submit_reason").asString()).isEqualTo("student");
        assertThat(code(post(attempt + "/submit", "s1", "student", null))).as("submit twice").isEqualTo(200);
        assertThat(code(save(attemptId, "s1", "mc", "A", 4))).isEqualTo(409);
        assertThat(code(get("/v1/exams/" + examId + "/attempts/current", "s1", "student"))).isEqualTo(404);

        JsonNode waiting = get(attempt + "/result", "s1", "student").getBody();
        assertThat(waiting.get("status").asString()).isEqualTo("awaiting_marking");
        assertThat(waiting.path("score").isNumber()).isFalse();
        assertThat(code(mark(attempt, "mc", 1))).as("marked by the server").isEqualTo(400);
        assertThat(code(mark(attempt, "text", 6))).as("more than the question is worth").isEqualTo(400);
        assertThat(mark(attempt, "text", 4).getBody().get("score").asInt()).isEqualTo(6);
        assertThat(get(attempt + "/result", "s1", "student").getBody().get("status").asString()).isEqualTo("final");

        JsonNode forMarking = get("/v1/exams/" + examId + "/attempts", "teacher", "instructor").getBody().get(0);
        assertThat(forMarking.get("attempt_id").asString()).isEqualTo(attemptId);
        assertThat(forMarking.get("marks")).hasSize(2);
        assertThat(get("/v1/attempts", "s1", "student").getBody()).hasSize(1);
        assertThat(get("/v1/attempts", "s2", "student").getBody()).isEmpty();
    }

    @Test
    void everyStudentGetsAPaperFromTheQuestionBank() {
        List<Map<String, Object>> pool = IntStream.range(0, 10).<Map<String, Object>>mapToObj(n -> Map.of("id", "q" + n,
                "prompt", "Number " + n, "type", "multiple_choice", "options", List.of("yes", "no"), "points", 3,
                "correct_option", "yes")).toList();
        String bankId = post("/v1/question-banks", "teacher", "instructor", Map.of("name", "Numbers", "questions", pool))
                .getBody().get("bank_id").asString();
        Map<String, Object> body = new HashMap<>(examBody(1));
        body.put("draws", List.of(Map.of("bank_id", bankId, "count", 4)));
        body.put("shuffle_questions", true);
        String examId = post("/v1/exams", "teacher", "instructor", body).getBody().get("exam_id").asString();
        JsonNode published = post("/v1/exams/" + examId + "/publish", "teacher", "instructor", null).getBody();
        assertThat(published.get("questions")).hasSize(12);
        assertThat(published.get("question_count").asInt()).isEqualTo(6);
        String draft = "/v1/exams/" + post("/v1/exams", "teacher", "instructor", body).getBody().get("exam_id").asString();
        assertThat(code(call(HttpMethod.DELETE, "/v1/question-banks/" + bankId, "teacher", "instructor", null)))
                .as("the exam has its own copy").isEqualTo(204);
        assertThat(code(post(draft + "/publish", "teacher", "instructor", null))).as("a draft has none").isEqualTo(404);

        String attemptId = start(examId, "s1");
        JsonNode first = get("/v1/attempts/" + attemptId, "s1", "student").getBody();
        assertThat(first.get("questions")).hasSize(6);
        assertThat(get("/v1/attempts/" + attemptId, "s1", "student").getBody().get("questions")).as("after a refresh")
                .isEqualTo(first.get("questions"));
        Set<String> mine = first.get("question_ids").valueStream().map(JsonNode::asString).collect(Collectors.toSet());
        String drawn = mine.stream().filter(id -> id.startsWith(bankId)).findFirst().orElseThrow();
        String notMine = published.get("questions").valueStream().map(question -> question.get("id").asString())
                .filter(id -> !mine.contains(id)).findFirst().orElseThrow();
        assertThat(code(save(attemptId, "s1", drawn, "yes", 1))).isEqualTo(200);
        assertThat(code(save(attemptId, "s1", notMine, "yes", 2))).as("a question of someone else's paper").isEqualTo(400);

        post("/v1/attempts/" + attemptId + "/submit", "s1", "student", null);
        JsonNode result = get("/v1/attempts/" + attemptId + "/result", "s1", "student").getBody();
        assertThat(result.get("max_score").asInt()).isEqualTo(2 + 5 + 4 * 3);
        assertThat(result.get("score").asInt()).isEqualTo(3);
        assertThat(code(mark("/v1/attempts/" + attemptId, notMine, 1))).isEqualTo(400);
    }

    @Test
    void examsAndAttemptsFromBeforeQuestionBanksStillWork() {
        String examId = publishedExam(1);
        String attemptId = start(examId, "s1");
        mongo.updateFirst(byId(examId), new Update().unset("draws"), "exams");
        mongo.updateFirst(byId(attemptId), new Update().unset("paper"), "attempts");
        assertThat(get("/v1/exams/" + examId, "teacher", "instructor").getBody().get("question_count").asInt()).isEqualTo(2);
        assertThat(get("/v1/attempts/" + attemptId, "s1", "student").getBody().get("questions")).hasSize(2);
        assertThat(code(save(attemptId, "s1", "mc", "B", 1))).isEqualTo(200);
    }

    private static Query byId(String id) { return Query.query(Criteria.where("_id").is(id)); }

    @Test
    void questionBanksAreCheckedAndChangesDontOverwriteEachOther() {
        Map<String, Object> question = Map.of("id", "q1", "prompt", "?", "type", "short_text", "points", 2);
        Map<String, Object> dearer = Map.of("id", "q2", "prompt", "?", "type", "short_text", "points", 3);
        JsonNode bank = post("/v1/question-banks", "teacher", "instructor", Map.of("name", "B", "questions", List.of(question))).getBody();
        String path = "/v1/question-banks/" + bank.get("bank_id").asString();
        assertThat(code(get(path, "s1", "student"))).isEqualTo(403);
        assertThat(get(path, "teacher", "instructor").getBody().at("/questions/0/id").asString()).isEqualTo("q1");

        Map<String, Object> change = Map.of("version", 1, "name", "B2", "questions", List.of(question, dearer));
        assertThat(put(path, "teacher", "instructor", change).getBody().get("version").asInt()).isEqualTo(2);
        assertThat(code(put(path, "other", "instructor", change))).as("read before the first change").isEqualTo(409);
        JsonNode listed = get("/v1/question-banks", "teacher", "instructor").getBody().get(0);
        assertThat(listed.get("question_count").asInt()).isEqualTo(2);
        assertThat(listed.path("points").isNumber()).as("different points").isFalse();

        assertThat(message(drawFrom(bank.get("bank_id").asString(), 1))).contains("same points");
        put(path, "teacher", "instructor", Map.of("version", 2, "name", "B3", "questions", List.of(question)));
        assertThat(get("/v1/question-banks", "teacher", "instructor").getBody().get(0).get("points").asInt()).isEqualTo(2);
        assertThat(message(drawFrom(bank.get("bank_id").asString(), 2))).contains("only 1 questions");
        assertThat(code(drawFrom("missing", 1))).isEqualTo(404);
        assertThat(drawFrom(bank.get("bank_id").asString(), 1).getBody().get("question_count").asInt()).isEqualTo(1);
    }

    @Test
    void anExamCanBeStartedOnlyBetweenItsDates() {
        Map<String, Object> body = new HashMap<>(examBody(1));
        body.put("opens_at", clock.instant().plusSeconds(600).toString());
        body.put("closes_at", clock.instant().plusSeconds(1200).toString());
        String examId = post("/v1/exams", "teacher", "instructor", body).getBody().get("exam_id").asString();
        String path = "/v1/exams/" + examId;
        post(path + "/publish", "teacher", "instructor", null);
        JsonNode listed = get("/v1/exams", "s1", "student").getBody().get(0);
        assertThat(Instant.parse(listed.get("server_time").asString())).isBefore(Instant.parse(listed.get("opens_at").asString()));

        ResponseEntity<JsonNode> early = post(path + "/attempts", "s1", "student", null);
        assertThat(code(early)).isEqualTo(409);
        assertThat(early.getBody().at("/error/message").asString()).startsWith("the exam opens at ");
        clock.advance(Duration.ofSeconds(1190));
        String attemptId = start(examId, "s1");
        clock.advance(Duration.ofMinutes(5));
        assertThat(code(save(attemptId, "s1", "mc", "B", 1))).as("who starts in time gets the whole time").isEqualTo(200);
        assertThat(post(path + "/attempts", "s2", "student", null).getBody().at("/error/message").asString())
                .startsWith("the exam closed at ");
    }

    private ResponseEntity<JsonNode> drawFrom(String bankId, int count) {
        return post("/v1/exams", "teacher", "instructor", Map.of("title", "Drawn", "duration_minutes", 10,
                "draws", List.of(Map.of("bank_id", bankId, "count", count))));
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
        assertThat(stored.at("/answers/text").asString()).isEqualTo("version " + (stored.get("sequence").asInt() - 1));
        assertThat(events("exam.answer.saved.v1", attemptId)).as("one event for every accepted save")
                .isEqualTo(codes.stream().filter(code -> code == 200).count());
    }

    @Test
    void manyStartsAtOnceGiveOneAttempt() throws Exception {
        String examId = publishedExam(3);
        List<String> ids = atOnce(8, n -> startWithKey(examId, "browser-tab-" + n).getBody().path("attempt_id").asString());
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
        assertThat(closed.get("submit_reason").asString()).isEqualTo("time_expired");
        assertThat(closed.at("/answers/mc").asString()).as("saved work is kept").isEqualTo("B");
        assertThat(get("/v1/attempts/" + extraTime, "slow", "student").getBody().get("status").asString()).isEqualTo("in_progress");
        assertThat(code(startWithKey(examId, "one-more-try"))).as("no attempts left").isEqualTo(409);
    }

    @Test
    void extraTimeGivenDuringTheExamMovesTheDeadline() {
        String examId = publishedExam(1);
        String path = "/v1/exams/" + examId + "/accommodations/s1";
        String attemptId = start(examId, "s1");
        String other = start(examId, "s2");
        Instant before = expiresAt(attemptId, "s1");
        Instant ofOther = expiresAt(other, "s2");
        put(path, "teacher", "instructor", Map.of("extra_time_percent", 50));
        assertThat(expiresAt(attemptId, "s1")).isEqualTo(before.plus(Duration.ofMinutes(30)));
        assertThat(expiresAt(other, "s2")).isEqualTo(ofOther);

        clock.advance(Duration.ofMinutes(61));
        expiryJob.closeExpiredAttempts();
        assertThat(code(save(attemptId, "s1", "mc", "B", 1))).isEqualTo(200);
        assertThat(attempts.closeExpired(attemptId, tenant)).as("the job had read the old deadline").isFalse();
        put(path, "teacher", "instructor", Map.of("extra_time_percent", 0));
        assertThat(expiresAt(attemptId, "s1")).as("time is never taken away").isEqualTo(before.plus(Duration.ofMinutes(30)));

        clock.advance(Duration.ofMinutes(30));
        put(path, "teacher", "instructor", Map.of("extra_time_percent", 200));
        assertThat(expiresAt(attemptId, "s1")).as("time that is over doesn't come back").isEqualTo(before.plus(Duration.ofMinutes(30)));
        assertThat(attempts.closeExpired(attemptId, tenant)).isTrue();
    }

    /** Both changes are on their way at once, and neither sees the other in its own view of the data. */
    @Test
    void extraTimeAndAStartAtTheSameMomentFindEachOther() {
        String examId = publishedExam(1);
        String path = "/v1/exams/" + examId + "/accommodations/";
        Map<String, Integer> half = Map.of("extra_time_percent", 50);
        whileSaving(AttemptDocument.class, () -> put(path + "s1", "teacher", "instructor", half));
        Instant shown = Instant.parse(post("/v1/exams/" + examId + "/attempts", "s1", "student", null).getBody()
                .get("expires_at").asString());
        assertThat(shown).as("the accommodation came during the start")
                .isCloseTo(clock.instant().plus(Duration.ofMinutes(90)), within(1, ChronoUnit.MINUTES));

        whileSaving(AccommodationDocument.class, () -> start(examId, "s2"));
        put(path + "s2", "teacher", "instructor", half);
        assertThat(expiresAt(attemptOf(examId, "s2"), "s2")).as("the start came during the accommodation")
                .isCloseTo(clock.instant().plus(Duration.ofMinutes(90)), within(1, ChronoUnit.MINUTES));
    }

    /** The save broke off between the accommodation and the open attempt. */
    @Test
    void aRefreshGivesTheExtraTimeThatTheOpenAttemptMissed() {
        String examId = publishedExam(1);
        start(examId, "s1");
        mongo.save(new AccommodationDocument(tenant, examId, "s1", 50, List.of()));
        assertThat(expiresAt(attemptOf(examId, "s1"), "s1"))
                .isCloseTo(clock.instant().plus(Duration.ofMinutes(90)), within(1, ChronoUnit.MINUTES));
    }

    /** Runs once, after the first document of this kind is written and before its transaction ends. */
    private void whileSaving(Class<?> kind, Runnable other) {
        AtomicBoolean done = new AtomicBoolean();
        events.addApplicationListener((ApplicationListener<AfterSaveEvent<?>>) event -> {
            if (kind.isInstance(event.getSource()) && done.compareAndSet(false, true)) other.run();
        });
    }

    private String attemptOf(String examId, String student) {
        return get("/v1/exams/" + examId + "/attempts/current", student, "student").getBody().get("attempt_id").asString();
    }

    @Test
    void everyAttemptOfALargeExamCanBeReached() {
        String examId = publishedExam(1);
        start(examId, "s1");
        Document first = mongo.findOne(Query.query(Criteria.where("exam_id").is(examId)), Document.class, "attempts");
        mongo.insert(IntStream.range(0, 500).mapToObj(n -> {
            Document copy = new Document(first);
            copy.putAll(Map.of("_id", first.getString("_id") + "-" + n, "student_id", "other-" + n));
            return copy;
        }).toList(), "attempts");
        String path = "/v1/exams/" + examId + "/attempts";

        JsonNode newest = get(path, "teacher", "instructor").getBody();
        String last = newest.get(499).get("attempt_id").asString();
        JsonNode rest = get(path + "?after=" + last, "teacher", "instructor").getBody();
        assertThat(rest).hasSize(1);
        Set<String> seen = newest.valueStream().map(attempt -> attempt.get("attempt_id").asString()).collect(Collectors.toSet());
        assertThat(seen).hasSize(500).doesNotContain(rest.at("/0/attempt_id").asString());
        assertThat(code(get(path + "?after=missing", "teacher", "instructor"))).isEqualTo(404);
    }

    private Instant expiresAt(String attemptId, String student) {
        return Instant.parse(get("/v1/attempts/" + attemptId, student, "student").getBody().get("expires_at").asString());
    }

    @Test
    void accommodationsAreListedAndChecked() {
        String path = "/v1/exams/" + publishedExam(1) + "/accommodations";
        assertThat(put(path + "/s1", "teacher", "instructor", Map.of("extra_time_percent", 25, "disabled_signals", List.of("camera")))
                .getBody().at("/disabled_signals/0").asString()).isEqualTo("camera");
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
        return refused.getBody().at("/error/message").asString();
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
