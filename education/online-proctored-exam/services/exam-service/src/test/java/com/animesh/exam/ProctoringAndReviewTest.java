// Author: Animesh Kumar Dubey
package com.animesh.exam;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.http.HttpMethod.DELETE;

import com.animesh.exam.review.RiskSignalListener;
import tools.jackson.core.JacksonException;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import java.time.Duration;
import java.time.Instant;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Predicate;
import org.apache.kafka.clients.consumer.Consumer;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.bson.Document;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.http.ResponseEntity;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.test.EmbeddedKafkaBroker;
import org.springframework.kafka.test.utils.KafkaTestUtils;

class ProctoringAndReviewTest extends IntegrationTest {
    private static final String NOTICE = "2026-12";
    private static final String REASON = "Two people in view.";
    @Autowired KafkaTemplate<String, String> kafka;
    @Autowired EmbeddedKafkaBroker broker;
    @Autowired ObjectMapper json;

    @Test
    void keepsOnlyWhatTheStudentAgreedTo() {
        String examId = publishedExam(1);
        put("/v1/exams/" + examId + "/accommodations/s1", "teacher", "instructor",
                Map.of("extra_time_percent", 0, "disabled_signals", List.of("microphone")));
        String attemptId = start(examId, "s1");
        String proctor = "/v1/attempts/" + attemptId + "/proctor";

        assertThat(code(get(proctor, "s1", "student"))).as("nothing before a choice").isEqualTo(404);
        assertThat(code(window(attemptId, 1, Map.of()))).isEqualTo(404);
        assertThat(code(consent(attemptId, "old", true))).as("an outdated notice").isEqualTo(400);
        assertThat(code(put(proctor + "/consent", "s1", "student", Map.of("notice_version", NOTICE, "camera", true))))
                .as("silence is not consent").isEqualTo(400);

        assertThat(consent(attemptId, NOTICE, true).getBody().get("active_signals")).hasToString("[\"browser\",\"camera\",\"keystrokes\"]");
        assertThat(code(window(attemptId, 1, Map.of("voice_seconds", 20, "gaze_away_seconds", 5)))).isEqualTo(202);
        assertThat(call(DELETE, proctor + "/consent", "s1", "student", null).getBody().get("active_signals")).hasSize(1);
        clock.advance(Duration.ofSeconds(30));
        assertThat(code(window(attemptId, 2, Map.of("gaze_away_seconds", 9, "paste_count", 1)))).isEqualTo(202);
        assertThat(code(window(attemptId, 2, Map.of()))).as("sent twice").isEqualTo(202);
        assertThat(get(proctor, "s1", "student").getBody().get("windows_received").asInt()).isEqualTo(2);

        JsonNode totals = event("proctor.features.v1", attemptId, sent -> sent.at("/payload/window_sequence").asInt() == 2).at("/payload/session");
        assertThat(totals.get("voice_seconds").asDouble()).as("switched off by the accommodation").isZero();
        assertThat(totals.get("gaze_away_seconds").asDouble()).as("nothing after the withdrawal").isEqualTo(5);
        assertThat(totals.get("paste_count").asInt()).isEqualTo(1);
    }

    @Test
    void refusesImpossibleMeasurementsAndLateWindows() {
        String attemptId = start(publishedExam(1), "s1");
        consent(attemptId, NOTICE, true);

        assertThat(code(window(attemptId, 1, Map.of("duration_seconds", 61)))).isEqualTo(400);
        assertThat(code(window(attemptId, 1, Map.of("duration_seconds", 0)))).isEqualTo(400);
        assertThat(code(window(attemptId, 1, Map.of("face_missing_seconds", 31)))).isEqualTo(400);
        assertThat(code(window(attemptId, 1, Map.of("paste_count", -1)))).isEqualTo(400);
        assertThat(code(window(attemptId, 1, Map.of()))).isEqualTo(202);
        assertThat(code(window(attemptId, 2, Map.of()))).isEqualTo(202);
        assertThat(code(window(attemptId, 3, Map.of()))).as("more time than has passed").isEqualTo(400);

        post("/v1/attempts/" + attemptId + "/submit", "s1", "student", null);
        assertThat(code(consent(attemptId, NOTICE, false))).isEqualTo(409);
        clock.advance(Duration.ofMinutes(3));
        assertThat(code(window(attemptId, 3, Map.of()))).isEqualTo(409);
    }

    @Test
    void anExamWithoutProctoringTakesNoConsent() {
        Map<String, Object> exam = new HashMap<>(examBody(1));
        exam.put("proctored", false);
        String examId = post("/v1/exams", "teacher", "instructor", exam).getBody().get("exam_id").asString();
        post("/v1/exams/" + examId + "/publish", "teacher", "instructor", null);
        assertThat(code(consent(start(examId, "s1"), NOTICE, true))).isEqualTo(409);
    }

    @Test
    void aSignalOpensOneCaseThatTwoPeopleSettle() {
        String attemptId = start(publishedExam(1), "s1");
        String studentView = "/v1/attempts/" + attemptId + "/review";
        consent(attemptId, NOTICE, true);
        window(attemptId, 1, Map.of("multiple_faces_seconds", 20));
        signal(attemptId, 0.4, false);
        signal(attemptId, 0.9, true);
        String caseId = waitForCase(attemptId, 0.9);
        signal(attemptId, 0.8, true);
        signal(attemptId, 0.95, true);
        assertThat(waitForCase(attemptId, 0.95)).as("still one case").isEqualTo(caseId);

        JsonNode detail = get("/v1/reviews/" + caseId, "r1", "reviewer").getBody();
        assertThat(detail.at("/risk/reasons/0/label").asString()).isEqualTo("More than one face");
        assertThat(detail.get("timeline")).hasSize(1);
        assertThat(detail.at("/session/camera").asBoolean()).isTrue();
        assertThat(deleteAfter("proctor_windows", attemptId)).as("an open case keeps its evidence").isNull();
        assertThat(code(get(studentView, "s1", "student"))).as("nothing to see during the exam").isEqualTo(404);
        assertThat(detail.get("attempt_status").asString()).isEqualTo("in_progress");
        assertThat(code(decide(caseId, "r1", "no_action"))).as("the rest of the exam could still show something").isEqualTo(409);
        post("/v1/attempts/" + attemptId + "/submit", "s1", "student", null);
        assertThat(code(appeal(attemptId))).as("nothing decided yet").isEqualTo(409);
        assertThat(get("/v1/reviews/" + caseId, "r1", "reviewer").getBody().get("attempt_status").asString()).isEqualTo("submitted");

        assertThat(code(decide(caseId, "r1", "guilty"))).isEqualTo(400);
        assertThat(decide(caseId, "r1", "needs_follow_up").getBody().get("status").asString()).isEqualTo("decided");
        assertThat(code(decide(caseId, "r2", "no_action"))).isEqualTo(409);
        assertThat(deleteAfter("proctor_windows", attemptId)).as("retention starts").isNotNull();
        JsonNode seen = get(studentView, "s1", "student").getBody();
        assertThat(seen.get("reason").asString()).isEqualTo(REASON);
        assertThat(seen.has("reviewer_id")).isFalse();
        assertThat(code(settle(caseId, "r2"))).as("no appeal yet").isEqualTo(409);

        assertThat(code(appeal(attemptId))).isEqualTo(201);
        assertThat(deleteAfter("risk_assessments", attemptId)).as("an appeal keeps the evidence").isNull();
        assertThat(code(settle(caseId, "r1"))).as("same reviewer").isEqualTo(403);
        assertThat(settle(caseId, "r2").getBody().at("/appeal/outcome").asString()).isEqualTo("overturned");
        assertThat(get(studentView, "s1", "student").getBody().at("/appeal/outcome").asString()).isEqualTo("overturned");
        assertThat(get("/v1/reviews?status=closed", "r1", "reviewer").getBody()).hasSize(1);
        assertThat(code(get("/v1/reviews?status=nonsense", "r1", "reviewer"))).isEqualTo(400);
        signal(attemptId, 0.97, true);
        await().atMost(Duration.ofSeconds(30)).until(() ->
                get("/v1/reviews/" + caseId, "r1", "reviewer").getBody().at("/risk/score").asDouble() == 0.97);
        assertThat(get("/v1/reviews?status=open", "r1", "reviewer").getBody()).as("a settled case stays settled").isEmpty();
        assertThat(deleteAfter("risk_assessments", attemptId)).as("a late signal of a settled case is deleted in time too").isNotNull();
        assertThat(event("review.case.opened.v1", caseId, sent -> true).at("/payload/source").asString()).isEqualTo("risk_model");
    }

    @Test
    void theSameScoreOpensTheCaseOnceTheModelAsksForAPerson() {
        String attemptId = start(publishedExam(1), "s1");
        signal(attemptId, 0.97, false);
        await().atMost(Duration.ofSeconds(30)).until(() -> mongo.findById(attemptId, Document.class, "risk_assessments") != null);
        signal(attemptId, 0.97, true);
        String caseId = waitForCase(attemptId, 0.97);
        signal(attemptId, 0.99, false);
        signal(attemptId, 0.98, true);
        assertThat(waitForCase(attemptId, 0.98)).as("an early signal that comes late changes nothing").isEqualTo(caseId);
    }

    @Test
    void aSignalSwitchedOffDuringTheExamCountsAtOnce() {
        String examId = publishedExam(1);
        String attemptId = start(examId, "s1");
        String accommodation = "/v1/exams/" + examId + "/accommodations/s1";
        consent(attemptId, NOTICE, true);
        assertThat(window(attemptId, 1, Map.of("gaze_away_seconds", 4)).getBody().get("active_signals")).hasSize(4);

        put(accommodation, "teacher", "instructor", Map.of("extra_time_percent", 0, "disabled_signals", List.of("camera")));
        clock.advance(Duration.ofSeconds(30));
        assertThat(window(attemptId, 2, Map.of("gaze_away_seconds", 9)).getBody().get("active_signals"))
                .as("the browser stops the camera").hasToString("[\"browser\",\"microphone\",\"keystrokes\"]");
        JsonNode sent = event("proctor.features.v1", attemptId, value -> value.at("/payload/window_sequence").asInt() == 2).get("payload");
        assertThat(sent.at("/session/gaze_away_seconds").asDouble()).isEqualTo(4);
        assertThat(sent.get("active_signals")).hasSize(3);

        put(accommodation, "teacher", "instructor", Map.of("extra_time_percent", 0, "disabled_signals", List.of()));
        assertThat(get("/v1/attempts/" + attemptId + "/proctor", "s1", "student").getBody().get("active_signals"))
                .as("nothing is switched on again without the student").hasSize(3);
        assertThat(consent(attemptId, NOTICE, true).getBody().get("active_signals")).hasSize(4);
    }

    @Test
    void whoSharesNothingIsMeasuredOnlyInTheBrowserAndHasNoReviewWithoutACase() {
        String attemptId = start(publishedExam(1), "s1");
        JsonNode session = consent(attemptId, NOTICE, false).getBody();
        assertThat(session.get("active_signals")).hasSize(1);
        assertThat(session.at("/active_signals/0").asString()).isEqualTo("browser");
        post("/v1/attempts/" + attemptId + "/submit", "s1", "student", null);
        assertThat(code(get("/v1/attempts/" + attemptId + "/review", "s1", "student"))).isEqualTo(404);
    }

    @Test
    void aReviewerCanOpenACaseByHandAndNoActionNeedsNoAppeal() {
        String attemptId = start(publishedExam(1), "s1");
        Map<String, Object> body = Map.of("attempt_id", attemptId);
        JsonNode opened = post("/v1/reviews", "r1", "reviewer", body).getBody();
        assertThat(opened.get("source").asString()).isEqualTo("manual");
        assertThat(post("/v1/reviews", "r2", "reviewer", body).getBody().get("case_id")).isEqualTo(opened.get("case_id"));
        assertThat(code(post("/v1/reviews", "r1", "reviewer", Map.of("attempt_id", "missing")))).isEqualTo(404);
        assertThat(code(get("/v1/reviews/missing", "r1", "reviewer"))).isEqualTo(404);
        assertThat(code(get("/v1/reviews", "s1", "student"))).isEqualTo(403);

        post("/v1/attempts/" + attemptId + "/submit", "s1", "student", null);
        decide(opened.get("case_id").asString(), "r1", "no_action");
        assertThat(code(appeal(attemptId))).isEqualTo(409);
    }

    @Test
    void unreadableAndUnknownSignalsDontStopTheListener() {
        kafka.send(RiskSignalListener.TOPIC, tenant, "not json");
        kafka.send(RiskSignalListener.TOPIC, tenant, "{\"tenant_id\": \"" + tenant + "\"}");
        kafka.send(RiskSignalListener.TOPIC, tenant, "{\"tenant_id\": \"" + tenant + "\", \"payload\": {}}");
        kafka.send(RiskSignalListener.TOPIC, tenant, "{\"payload\": {\"attempt_id\": \"a\"}}");
        signal("no-such-attempt", 0.99, true);

        String attemptId = start(publishedExam(1), "s1");
        signal(attemptId, 0.9, true);
        waitForCase(attemptId, 0.9);
        assertThat(get("/v1/reviews", "r1", "reviewer").getBody()).hasSize(1);
        assertThat(message(RiskSignalListener.TOPIC + ".dlq", tenant, value -> true)).isEqualTo("not json");
    }

    @Test
    void policySearchAnswersOrSaysThatItIsDown() {
        assertThat(get("/v1/policies/search?q=other people", "r1", "reviewer").getBody().at("/passages/0/document_id").asString())
                .isEqualTo("exam-conduct");
        assertThat(get("/v1/policies/search?q=break", "r1", "reviewer").getBody().at("/error/code").asString()).isEqualTo("UNAVAILABLE");
        assertThat(code(get("/v1/policies/search?q=x", "s1", "student"))).isEqualTo(403);
        assertThat(get("/v1/proctoring/notice", "s1", "student").getBody().get("sections")).hasSize(5);
    }

    private ResponseEntity<JsonNode> consent(String attemptId, String version, boolean yes) {
        return put("/v1/attempts/" + attemptId + "/proctor/consent", "s1", "student",
                Map.of("notice_version", version, "camera", yes, "microphone", yes, "keystrokes", yes));
    }

    private ResponseEntity<JsonNode> window(String attemptId, int sequence, Map<String, Object> measured) {
        Map<String, Object> body = new HashMap<>(Map.of("sequence", sequence, "started_at", Instant.now().toString(),
                "duration_seconds", 30, "camera_seconds", 30, "microphone_seconds", 30));
        body.putAll(measured);
        return post("/v1/attempts/" + attemptId + "/proctor/windows", "s1", "student", body);
    }

    private ResponseEntity<JsonNode> decide(String caseId, String reviewer, String outcome) {
        return put("/v1/reviews/" + caseId + "/decision", reviewer, "reviewer", Map.of("outcome", outcome, "reason", REASON));
    }

    private ResponseEntity<JsonNode> settle(String caseId, String reviewer) {
        return put("/v1/reviews/" + caseId + "/appeal-decision", reviewer, "reviewer", Map.of("outcome", "overturned", "reason", "Explained."));
    }

    private ResponseEntity<JsonNode> appeal(String attemptId) {
        return post("/v1/attempts/" + attemptId + "/appeal", "s1", "student", Map.of("statement", "My sister came in to fetch her charger."));
    }

    private void signal(String attemptId, double score, boolean review) {
        Map<String, Object> payload = Map.of("signal_id", "signal-" + score, "attempt_id", attemptId, "model_version", "test",
                "model_kind", "additive", "score", score, "threshold", 0.76, "requires_human_review", review, "observed_seconds", 30,
                "reasons", List.of(Map.of("feature", "multiple_faces_rate", "label", "More than one face", "value", 0.6, "contribution", 4)),
                "data_quality", List.of(Map.of("code", "short_session", "message", "Little was measured")));
        try {
            kafka.send(RiskSignalListener.TOPIC, attemptId, json.writeValueAsString(Map.of("tenant_id", tenant, "payload", payload))).join();
        } catch (JacksonException error) {
            throw new AssertionError(error);
        }
    }

    private String waitForCase(String attemptId, double score) {
        return await().atMost(Duration.ofSeconds(30)).until(() -> {
            for (JsonNode review : get("/v1/reviews?status=open", "r1", "reviewer").getBody()) {
                if (review.get("attempt_id").asString().equals(attemptId) && review.get("score").asDouble() == score) {
                    return review.get("case_id").asString();
                }
            }
            return null;
        }, caseId -> caseId != null);
    }

    private Object deleteAfter(String collection, String attemptId) {
        Criteria either = new Criteria().orOperator(Criteria.where("attempt_id").is(attemptId), Criteria.where("_id").is(attemptId));
        return mongo.findOne(Query.query(either), Document.class, collection).get("delete_after");
    }

    /** The first event about this aggregate that fits, read from Kafka and not from the database. */
    private JsonNode event(String topic, String aggregateId, Predicate<JsonNode> fits) {
        return parse(message(topic, aggregateId, value -> fits.test(parse(value))));
    }

    private String message(String topic, String key, Predicate<String> fits) {
        Map<String, Object> settings = KafkaTestUtils.consumerProps(broker.getBrokersAsString(), "test-" + System.nanoTime(), "false");
        settings.put("auto.offset.reset", "earliest");
        try (Consumer<String, String> consumer = new DefaultKafkaConsumerFactory<>(settings, new StringDeserializer(), new StringDeserializer()).createConsumer()) {
            consumer.subscribe(List.of(topic));
            return await().pollInSameThread().atMost(Duration.ofSeconds(30)).until(() -> {
                for (ConsumerRecord<String, String> found : consumer.poll(Duration.ofMillis(300))) {
                    if (key.equals(found.key()) && fits.test(found.value())) return found.value();
                }
                return null;
            }, value -> value != null);
        }
    }

    private JsonNode parse(String value) {
        try {
            return json.readTree(value);
        } catch (JacksonException error) {
            throw new AssertionError(error);
        }
    }

    private static int code(ResponseEntity<?> response) { return response.getStatusCode().value(); }
}
