// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.asyncDispatch;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.commerce.PlatformTest;
import com.animesh.commerce.outbox.OutboxRelay;
import io.micrometer.core.instrument.MeterRegistry;
import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;
import tools.jackson.databind.JsonNode;

/** An investigation from the analyst's request through Kafka and back to the approver. */
class InvestigationTest extends PlatformTest {
    private static final Map<String, Object> INPUT = Map.of("affectedSkus", List.of("SKU-1"), "region", "west",
            "signals", List.of(Map.of("source", "carrier", "entity_id", "hub-7", "description", "Closed",
                    "observed_at", "2026-12-20T05:00:00Z"), Map.of("source", "order", "entity_id", "o-1",
                    "description", "Late", "observed_at", "2026-12-20T05:00:00Z", "attributes", Map.of("orders", 5))));
    @Autowired private OutboxRelay relay;
    @Autowired private InvestigationRepository investigations;
    @Autowired private InvestigationStepRepository steps;
    @Autowired private InvestigationService service;
    @Autowired private MeterRegistry meters;

    private String start(String tenant, String caseId) throws Exception {
        return json(post("/api/v1/cases/" + caseId + "/investigations", INPUT, analyst(tenant))
                .andExpect(status().isAccepted())).get("id").asString();
    }

    private double expired() {
        return meters.get("commerce.investigations.expired").counter().count();
    }

    private void result(String id, String status, Object analysis) {
        service.apply(new InvestigationMessages.Result(1, id, status, JSON.valueToTree(analysis), 7, null));
    }

    @Test
    void theRequestTheStepsAndTheResultTravelThroughKafka() throws Exception {
        String caseId = newCase("t-inv", "Hub 7 closed");
        String path = "/api/v1/cases/" + caseId + "/investigations";
        String id = start("t-inv", caseId);
        post(path, INPUT, analyst("t-inv")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("INVESTIGATION_RUNNING"));

        while (relay.relayDue() > 0) { }
        var sent = find(InvestigationMessages.REQUESTS, value -> value.contains(id));
        JsonNode message = JSON.readTree(sent.value());
        assertThat(sent.key()).isEqualTo(caseId);
        assertThat(message.get("tenantId").asString()).isEqualTo("t-inv");
        assertThat(message.get("request").get("event_id").asString()).isEqualTo(caseId);
        assertThat(message.get("request").get("signals").get(0).get("attributes").isEmpty()).isTrue();
        assertThat(message.get("request").get("signals").get(1).get("attributes").get("orders").asInt()).isEqualTo(5);
        assertThat(Instant.parse(message.get("deadline").asString())).isAfter(Instant.now().plusSeconds(500));

        String step = "{\"schemaVersion\":1,\"investigationId\":\"%s\",\"seq\":%d,\"agent\":\"%s\",\"kind\":\"plan\",\"text\":\"Step %d\"}";
        kafka.send(InvestigationMessages.PROGRESS, id, step.formatted(id, 1, "supervisor", 1)).get();
        kafka.send(InvestigationMessages.PROGRESS, id, step.formatted(id, 1, "supervisor", 1)).get();
        kafka.send(InvestigationMessages.PROGRESS, id, step.formatted(id, 2, "inventory", 2)).get();
        await(() -> steps.after(id, 1).size() == 1);
        get(path + "/" + id, approver("t-inv")).andExpect(jsonPath("$.status").value("RUNNING"))
                .andExpect(jsonPath("$.result").isEmpty());

        MvcResult stream = mvc.perform(MockMvcRequestBuilders.get(path + "/" + id + "/stream")
                .header("Last-Event-ID", "1").with(analyst("t-inv"))).andReturn();
        await(() -> stream.getResponse().getContentAsString().contains("Step 2"));
        kafka.send(InvestigationMessages.RESULTS, id, "{\"schemaVersion\":1,\"investigationId\":\"" + id
                + "\",\"status\":\"DONE\",\"analysis\":{\"risk_band\":\"high\"},\"modelCalls\":9}").get();
        stream.getAsyncResult(20_000);
        mvc.perform(asyncDispatch(stream)).andExpect(status().isOk());
        assertThat(stream.getResponse().getContentAsString().replace(": ", ":")).contains("event:step").contains("id:2")
                .doesNotContain("Step 1").contains("event:finished\ndata:DONE");

        get(path + "/" + id, approver("t-inv")).andExpect(jsonPath("$.status").value("DONE"))
                .andExpect(jsonPath("$.modelCalls").value(9)).andExpect(jsonPath("$.result.risk_band").value("high"));
        get(path, approver("t-inv")).andExpect(jsonPath("$[0].id").value(id)).andExpect(jsonPath("$[0].result").isEmpty());
        get(path + "/" + id, approver("t-else")).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("INVESTIGATION_NOT_FOUND"));

        // The approver has to name what they saw, and it is kept with the decision.
        Map<String, Object> decision = Map.of("decision", "REJECTED", "reason", "Too late");
        post("/api/v1/cases/" + caseId + "/approvals", decision, approver("t-inv")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("NEWER_INVESTIGATION_EXISTS"));
        post("/api/v1/cases/" + caseId + "/approvals", Map.of("decision", "REJECTED", "reason", "Too late",
                "investigationId", id), approver("t-inv")).andExpect(status().isCreated())
                .andExpect(jsonPath("$.investigationId").value(id));
        post(path, INPUT, analyst("t-inv")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("CASE_STATUS_CONFLICT"));
    }

    @Test
    void messagesThatCannotBeReadGoToTheDeadLetterTopic() throws Exception {
        kafka.send(InvestigationMessages.RESULTS, "x", "not json").get();
        kafka.send(InvestigationMessages.RESULTS, "x", "null").get();
        kafka.send(InvestigationMessages.PROGRESS, "x", "{\"schemaVersion\":2,\"investigationId\":\"a\"}").get();
        assertThat(find(InvestigationMessages.RESULTS + ".dlt", "not json"::equals)).isNotNull();
        assertThat(find(InvestigationMessages.RESULTS + ".dlt", "null"::equals)).isNotNull();
        assertThat(find(InvestigationMessages.PROGRESS + ".dlt", value -> value.contains("\"a\""))).isNotNull();
    }

    /** The agents' work is done and paid for, so no outage may cost its result. */
    @Test
    void aResultWaitsUntilTheDatabaseIsBack() throws Exception {
        String id = start("t-away", newCase("t-away", "Hub 11 closed"));
        databaseAway(true);
        try {
            kafka.send(InvestigationMessages.RESULTS, id, "{\"schemaVersion\":1,\"investigationId\":\"" + id
                    + "\",\"status\":\"DONE\",\"analysis\":{\"risk_band\":\"high\"},\"modelCalls\":9}").get();
            Thread.sleep(6000); // More than three tries, each of which waits a second for a connection.
        } finally {
            databaseAway(false);
        }
        await(() -> {
            try {
                return investigations.findById(id).orElseThrow().getStatus() == Investigation.Status.DONE;
            } catch (CannotCreateTransactionException stillAway) {
                return false;
            }
        });
    }

    /** After a long outage the timer runs before the waiting result is read. */
    @Test
    void aResultThatWaitedLongerThanTheTimeLimitIsStillStored() throws Exception {
        String caseId = newCase("t-long", "Hub 14 closed");
        String id = start("t-long", caseId);
        clock.forward(Duration.ofMinutes(11));
        service.expire();
        service.apply(new InvestigationMessages.Result(1, id, "FAILED", null, 3, "MODEL_UNAVAILABLE"));
        assertThat(investigations.findById(id).orElseThrow().getErrorCode()).as("nothing to keep").isEqualTo("TIMED_OUT");

        result(id, "DONE", Map.of("risk_band", "high"));
        result(id, "DONE", Map.of("risk_band", "low"));  // a repeat changes nothing
        get("/api/v1/cases/" + caseId + "/investigations/" + id, approver("t-long"))
                .andExpect(jsonPath("$.status").value("DONE")).andExpect(jsonPath("$.errorCode").isEmpty())
                .andExpect(jsonPath("$.modelCalls").value(7)).andExpect(jsonPath("$.result.risk_band").value("high"));
        post("/api/v1/cases/" + caseId + "/approvals", Map.of("decision", "REJECTED", "reason", "r"), approver("t-long"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("NEWER_INVESTIGATION_EXISTS"));
        start("t-long", caseId);
    }

    @Test
    void attributesTheAgentsCannotReadAreRefusedAtOnce() throws Exception {
        String caseId = newCase("t-attr", "Hub 12 closed");
        String body = "{\"affectedSkus\":[\"SKU-1\"],\"region\":\"west\",\"signals\":[{\"source\":\"carrier\","
                + "\"entity_id\":\"hub-7\",\"description\":\"Closed\",\"observed_at\":\"2026-12-20T05:00:00Z\","
                + "\"attributes\":{\"x\":%s}}]}";
        for (String wrong : List.of("null", "[1]", "{\"y\":1}")) {
            post("/api/v1/cases/" + caseId + "/investigations", body.formatted(wrong), analyst("t-attr"))
                    .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        }
        for (String right : List.of("\"text\"", "5", "2.5", "true")) {
            post("/api/v1/cases/" + newCase("t-attr", "Hub 13 closed") + "/investigations", body.formatted(right),
                    analyst("t-attr")).andExpect(status().isAccepted());
        }
    }

    @Test
    void everyInvestigationEndsAndMayThenBeStartedAgain() throws Exception {
        String caseId = newCase("t-end", "Hub 9 closed");
        String late = start("t-end", caseId);
        assertThat(service.expire()).isZero();
        clock.forward(Duration.ofMinutes(11));
        double before = expired();
        int ended = service.expire();
        assertThat(ended).isPositive();
        assertThat(expired() - before).as("the alert counts them").isEqualTo(ended);
        Investigation expired = investigations.findById(late).orElseThrow();
        assertThat(expired.getStatus()).isEqualTo(Investigation.Status.FAILED);
        assertThat(expired.getErrorCode()).isEqualTo("TIMED_OUT");
        assertThat(expired.getFinishedAt()).isAfter(expired.getExpiresAt());
        assertThat(expired.getRequestedBy()).isEqualTo("analyst-1");
        assertThat(expired.getRequest()).contains("SKU-1");

        String second = start("t-end", caseId);
        result(late, "DONE", Map.of("risk_band", "low"));  // there is a newer one, so this changes nothing
        result("inv-unknown", "DONE", Map.of());
        service.progress(new InvestigationMessages.Progress(1, late, 1, "inventory", "finding", "late"));
        assertThat(investigations.findById(late).orElseThrow().getStatus()).isEqualTo(Investigation.Status.FAILED);
        assertThat(steps.after(late, 0)).isEmpty();

        service.apply(new InvestigationMessages.Result(1, second, "FAILED", null, 3, "MODEL_UNAVAILABLE"));
        assertThat(investigations.findById(second).orElseThrow().getModelCalls()).as("they were paid for").isEqualTo(3);
        String third = start("t-end", caseId);
        result(third, "DONE", null);                 // finished without an analysis is a failure
        String fourth = start("t-end", caseId);
        service.apply(new InvestigationMessages.Result(1, fourth, "DONE", null, 0, null));
        String fifth = start("t-end", caseId);
        result(fifth, "INSUFFICIENT", Map.of("risk_band", "unknown"));
        assertThat(investigations.findByTenantIdAndCaseIdOrderByCreatedAtDesc("t-end", caseId))
                .extracting(run -> run.getStatus() + ":" + run.getErrorCode()).containsExactly("INSUFFICIENT:null",
                        "FAILED:NO_RESULT", "FAILED:NO_RESULT", "FAILED:MODEL_UNAVAILABLE", "FAILED:TIMED_OUT");

        // A failed run has no evidence to show, so a decision does not have to name it.
        String other = newCase("t-end", "Hub 10 closed");
        service.apply(new InvestigationMessages.Result(1, start("t-end", other), "FAILED", null, 0, "X"));
        post("/api/v1/cases/" + other + "/approvals", Map.of("decision", "REJECTED", "reason", "r"), approver("t-end"))
                .andExpect(status().isCreated());
        assertThat(investigations.countByStatusIn(List.of(Investigation.Status.QUEUED)))
                .isEqualTo(investigations.findAll().stream().filter(i -> i.getStatus() == Investigation.Status.QUEUED).count());
    }

    @Test
    void aQuietStreamStaysOpenAndAnUnknownInvestigationEndsIt() throws Exception {
        InvestigationRepository store = mock(InvestigationRepository.class);
        InvestigationStepRepository none = mock(InvestigationStepRepository.class);
        Investigation open = new Investigation("i", "c", "t", "{}", "u", Instant.now(), Instant.now());
        when(store.findById("i")).thenReturn(Optional.of(open)).thenAnswer(call -> {
            clock.forward(Duration.ofSeconds(20));
            return Optional.of(open);
        }).thenReturn(Optional.empty());
        when(none.after(any(), anyInt())).thenReturn(List.of());
        ProgressStream stream = new ProgressStream(store, none,
                new InvestigationProperties(Duration.ofMinutes(10), Duration.ofMillis(1)), clock);
        SseEmitter emitter = mock(SseEmitter.class);
        stream.follow(emitter, "i", 0);
        verify(emitter, org.mockito.Mockito.times(2)).send(any(SseEmitter.SseEventBuilder.class));

        // A browser that went away ends the work without an error, anything else is reported.
        SseEmitter gone = mock(SseEmitter.class);
        when(store.findById("i")).thenReturn(Optional.empty());
        doThrow(new IOException("closed")).when(gone).send(any(SseEmitter.SseEventBuilder.class));
        assertThatThrownBy(() -> stream.follow(gone, "i", 0)).isInstanceOf(IOException.class);
        SseEmitter real = stream.open("i", 0);
        real.completeWithError(new IOException("closed"));
        when(store.findById("broken")).thenThrow(new IllegalArgumentException("database"));
        SseEmitter failed = stream.open("broken", 0);
        assertThat(failed.getTimeout()).isEqualTo(Duration.ofMinutes(12).toMillis());
        verify(gone, never()).complete();
        Thread.sleep(200);
    }
}
