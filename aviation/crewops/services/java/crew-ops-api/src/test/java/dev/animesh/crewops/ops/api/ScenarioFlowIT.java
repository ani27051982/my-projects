// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.controller;
import static dev.animesh.crewops.ops.support.Users.user;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.request;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;
import java.util.List;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import dev.animesh.crewops.common.events.BriefingReady;
import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryOption;
import dev.animesh.crewops.common.events.RecoveryOptions;
import dev.animesh.crewops.common.events.RecoveryRequested;
import dev.animesh.crewops.common.events.RiskItem;
import dev.animesh.crewops.common.events.RiskItemsEvent;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyResponse;
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.service.ScenarioStream;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.TopicProbe;

class ScenarioFlowIT extends IntegrationTestBase {

    @Autowired
    ScenarioStream stream;

    private String statusOf(String scenarioId) {
        return jdbc.sql("SELECT status FROM ops.scenario WHERE scenario_id = ?").param(scenarioId)
                .query(String.class).single();
    }

    private String openScenario(String cluster) throws Exception {
        MvcResult result = mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"cluster_id": "%s", "crew_ids": ["C-041", "C-042"], "risk_ids": ["r-1"]}""".formatted(cluster)))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("REQUESTED"))
                .andExpect(jsonPath("$.roster_version").value(118))
                .andReturn();
        return EventJson.mapper().readTree(result.getResponse().getContentAsString()).get("scenario_id").asString();
    }

    private void sendOptions(String scenarioId, String status, String... optionIds) throws Exception {
        List<RecoveryOption> options = new java.util.ArrayList<>();
        for (int i = 0; i < optionIds.length; i++) {
            options.add(new RecoveryOption(optionIds[i], optionIds.length - i, 100.0 + i, 0.9, 2,
                    List.of(Change.reserve("P-0412", "C-041", "R-007")), "plan " + optionIds[i]));
        }
        String json = EventJson.write(new RecoveryOptions("e-" + scenarioId + status,
                Instant.now(), scenarioId, 118L, status, true, 1.2, List.of(), options));
        assertThat(ContractFiles.validateEvent(Topics.RECOVERY_OPTIONS, json)).isEmpty();
        publish(Topics.RECOVERY_OPTIONS, scenarioId, json);
    }

    private String readyScenario(String cluster, String... optionIds) throws Exception {
        String id = openScenario(cluster);
        sendOptions(id, "OPTIMAL", optionIds);
        await().atMost(Duration.ofSeconds(30)).until(() -> statusOf(id).equals("OPTIONS_READY"));
        return id;
    }

    private static MockHttpServletRequestBuilder approve(String scenarioId, String optionId, String key) {
        MockHttpServletRequestBuilder b = post("/api/v1/scenarios/{id}/approve", scenarioId)
                .with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                .content("{\"option_id\": \"" + optionId + "\"}");
        return key == null ? b : b.header("Idempotency-Key", key);
    }

    @Test
    void riskItemsOpenOneScenarioPerClusterAndRequestPlans() throws Exception {
        RiskItemsEvent event = new RiskItemsEvent("ev-1", Instant.now(), "run-7", 0.6, List.of(
                new RiskItem("r-1", "C-041", "DUTY_BREACH", 0.9, "P-0412", List.of("L1"), "cl-A"),
                new RiskItem("r-2", "C-042", "MISSED_CONNECTION", 0.7, "P-0413", null, "cl-A"),
                new RiskItem("r-3", "C-099", "DUTY_BREACH", 0.8, "P-0500", null, "cl-B")));
        try (TopicProbe probe = new TopicProbe(KAFKA.getBootstrapServers(), Topics.RECOVERY_REQUESTED)) {
            String riskJson = EventJson.write(event);
            assertThat(ContractFiles.validateEvent(Topics.RISK_ITEMS, riskJson)).isEmpty();
            publish(Topics.RISK_ITEMS, "run-7", riskJson);

            List<ConsumerRecord<String, String>> requests = probe.await(2, v -> v.contains("cl-A") || v.contains("cl-B"));
            for (ConsumerRecord<String, String> r : requests) {
                assertThat(ContractFiles.validateEvent(Topics.RECOVERY_REQUESTED, r.value())).isEmpty();
                RecoveryRequested req = EventJson.read(r.value(), RecoveryRequested.class);
                assertThat(req.rosterVersion()).isEqualTo(118);
                assertThat(req.deadlineS()).isEqualTo(60);
                assertThat(r.key()).isEqualTo(req.clusterId());
            }
        }
        assertThat(count("SELECT count(*) FROM ops.scenario")).isEqualTo(2);
        assertThat(jdbc.sql("SELECT crew_ids FROM ops.scenario WHERE cluster_id = 'cl-A'")
                .query((rs, n) -> List.of((String[]) rs.getArray(1).getArray())).single())
                .containsExactly("C-041", "C-042");
        assertThat(count("SELECT count(*) FROM ops.scenario WHERE deadline > created_at + interval '59 seconds'"))
                .isEqualTo(2);

        publish(Topics.RISK_ITEMS, "run-8", EventJson.write(new RiskItemsEvent("ev-2", Instant.now(), "run-8", 0.6,
                List.of(new RiskItem("r-9", "C-041", "DUTY_BREACH", 0.9, "P-0412", null, "cl-A")))));
        String briefing = EventJson.write(new BriefingReady("ev-b", Instant.now(), "b-1", "shift-1", 1, true, null));
        assertThat(ContractFiles.validateEvent(Topics.BRIEFING_READY, briefing)).isEmpty();
        publish(Topics.BRIEFING_READY, "b-1", briefing);
        await().atMost(Duration.ofSeconds(30)).until(() -> count("SELECT count(*) FROM ops.audit_event WHERE action = 'BRIEFING_READY'") == 1);
        assertThat(count("SELECT count(*) FROM ops.scenario")).isEqualTo(2);
        assertThat(count("SELECT count(*) FROM ops.audit_event WHERE action = 'SCENARIO_OPENED'")).isEqualTo(2);
    }

    @Test
    void optionsMakeTheScenarioReadyAndApprovalAppliesItOnce() throws Exception {
        MvcResult sse = mvc.perform(get("/api/v1/stream").with(viewer())).andExpect(request().asyncStarted()).andReturn();
        String id = readyScenario("cl-C", "opt-a", "opt-b");

        mvc.perform(get("/api/v1/scenarios/{id}", id).with(viewer()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.scenario.status").value("OPTIONS_READY"))
                .andExpect(jsonPath("$.options.length()").value(2))
                .andExpect(jsonPath("$.options[0].option_id").value("opt-b"))
                .andExpect(jsonPath("$.options[0].changes[0].type").value("RESERVE"));
        mvc.perform(get("/api/v1/scenarios").with(viewer())).andExpect(jsonPath("$[0].scenario_id").value(id));

        mvc.perform(approve(id, "opt-a", "key-1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.outcome").value("APPLIED"))
                .andExpect(jsonPath("$.roster_version").value(119))
                .andExpect(jsonPath("$.replayed").value(false));
        assertThat(roster.applied).singleElement().satisfies(c -> {
            assertThat(c.expectedVersion()).isEqualTo(118);
            assertThat(c.approvedBy()).isEqualTo("ops-anna");
            assertThat(c.changes()).containsExactly(Change.reserve("P-0412", "C-041", "R-007"));
        });
        assertThat(statusOf(id)).isEqualTo("APPLIED");
        String decisionId = jdbc.sql("SELECT decision_id FROM ops.decision").query(String.class).single();
        assertThat(redis.opsForValue().get("idem:key-1")).isEqualTo(decisionId);

        mvc.perform(approve(id, "opt-a", "key-1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.decision_id").value(decisionId))
                .andExpect(jsonPath("$.replayed").value(true));
        assertThat(roster.applied).hasSize(1);

        mvc.perform(approve(id, "opt-b", "key-2")).andExpect(status().isConflict());
        assertThat(sse.getResponse().getContentAsString()).contains("event:scenario").contains(id);
        assertThat(stream.subscribers()).isPositive();
    }

    @Test
    void aMovedRosterIsRejectedAndTheScenarioCanBeResolvedAgain() throws Exception {
        String id = readyScenario("cl-D", "opt-c");
        roster.next.set(new ApplyResponse.VersionMoved(120));

        mvc.perform(approve(id, "opt-c", "key-3"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.outcome").value("REJECTED_VERSION"))
                .andExpect(jsonPath("$.current_version").value(120))
                .andExpect(jsonPath("$.resolve_required").value(true));
        assertThat(statusOf(id)).isEqualTo("OPTIONS_READY");
        mvc.perform(approve(id, "opt-c", "key-3")).andExpect(status().isConflict())
                .andExpect(jsonPath("$.replayed").value(true));

        roster.version.set(120);
        try (TopicProbe probe = new TopicProbe(KAFKA.getBootstrapServers(), Topics.RECOVERY_REQUESTED)) {
            mvc.perform(post("/api/v1/scenarios/{id}/resolve", id).with(controller("ops-anna")))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.status").value("REQUESTED"))
                    .andExpect(jsonPath("$.roster_version").value(120));
            probe.await(1, v -> v.contains(id) && v.contains("\"roster_version\":120"));
        }
    }

    @Test
    void aGuardFailureIsReportedWithItsViolations() throws Exception {
        String id = readyScenario("cl-E", "opt-d");
        roster.next.set(new ApplyResponse.GuardFailed(List.of(new RosterViolation("R-007", "MIN_REST", "rest 8.50 h"))));

        mvc.perform(approve(id, "opt-d", "key-4"))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.outcome").value("REJECTED_GUARD"))
                .andExpect(jsonPath("$.violations[0].crew_id").value("R-007"))
                .andExpect(jsonPath("$.violations[0].code").value("MIN_REST"));
        assertThat(statusOf(id)).isEqualTo("OPTIONS_READY");
        assertThat(count("SELECT count(*) FROM ops.decision WHERE outcome = 'REJECTED_GUARD'")).isOne();
    }

    @Test
    void aConcurrentApprovalWithTheSameKeyReturnsTheStoredDecision() throws Exception {
        String id = readyScenario("cl-F", "opt-e");
        redis.opsForValue().set("idem:key-5", "pending");
        roster.beforeApply.set(() -> jdbc.sql("""
                INSERT INTO ops.decision (decision_id, scenario_id, option_id, decided_by, idempotency_key, outcome, detail)
                VALUES ('dec-other', ?, 'opt-e', 'ops-bob', 'key-5', 'APPLIED',
                        '{"decision_id":"dec-other","scenario_id":"x","option_id":"opt-e","outcome":"APPLIED",
                          "roster_version":119,"resolve_required":false,"replayed":false}'::jsonb)""")
                .param(id).update());

        mvc.perform(approve(id, "opt-e", "key-5"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.decision_id").value("dec-other"))
                .andExpect(jsonPath("$.replayed").value(true));
    }

    @Test
    void noLegalPlanAndStrayOptionsAreHandled() throws Exception {
        String id = openScenario("cl-G");
        sendOptions(id, "NO_LEGAL_PLAN");
        await().atMost(Duration.ofSeconds(30)).until(() -> statusOf(id).equals("NO_LEGAL_PLAN"));
        sendOptions("sc-unknown", "OPTIMAL", "opt-x");
        sendOptions(id, "OPTIMAL", "opt-late");
        String other = openScenario("cl-H");
        sendOptions(other, "FEASIBLE", "opt-f");
        await().atMost(Duration.ofSeconds(30)).until(() -> statusOf(other).equals("OPTIONS_READY"));
        assertThat(count("SELECT count(*) FROM ops.recovery_option WHERE option_id IN ('opt-x', 'opt-late')")).isZero();
    }

    @Test
    void approvalIsValidated() throws Exception {
        String id = readyScenario("cl-I", "opt-g");
        String requested = openScenario("cl-J");
        String other = readyScenario("cl-K", "opt-h");

        mvc.perform(approve(id, "opt-g", null)).andExpect(status().isBadRequest());
        mvc.perform(approve(id, "opt-g", " ")).andExpect(status().isBadRequest());
        mvc.perform(approve(id, "", "k-a")).andExpect(status().isBadRequest());
        mvc.perform(approve("sc-nope", "opt-g", "k-b")).andExpect(status().isNotFound());
        mvc.perform(approve(id, "opt-h", "k-c")).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.detail", containsString("not part of")));
        mvc.perform(approve(requested, "opt-h", "k-d")).andExpect(status().isNotFound());
        mvc.perform(post("/api/v1/scenarios/{id}/approve", other).with(viewer())
                        .header("Idempotency-Key", "k-e").contentType(MediaType.APPLICATION_JSON).content("{\"option_id\":\"opt-h\"}"))
                .andExpect(status().isForbidden());
        mvc.perform(post("/api/v1/scenarios/{id}/approve", other)
                        .header("Idempotency-Key", "k-f").contentType(MediaType.APPLICATION_JSON).content("{\"option_id\":\"opt-h\"}"))
                .andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/scenarios/sc-nope").with(viewer())).andExpect(status().isNotFound());
        assertThat(roster.applied).isEmpty();
    }

    @Test
    void approvingAScenarioThatIsNotReadyIsAConflict() throws Exception {
        String id = openScenario("cl-L");
        jdbc.sql("""
                INSERT INTO ops.recovery_option (option_id, scenario_id, rank, cost, robustness, changes)
                VALUES ('opt-early', ?, 1, 1, 0.5, '[]'::jsonb)""").param(id).update();
        mvc.perform(approve(id, "opt-early", "k-g")).andExpect(status().isConflict());
    }

    @Test
    void manualOpenIsValidatedAndNeedsTheRosterVersion() throws Exception {
        openScenario("cl-M");
        mvc.perform(post("/api/v1/scenarios").with(user("sched-sam", "scheduler")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"cl-M\", \"crew_ids\": [\"C-1\"]}"))
                .andExpect(status().isConflict());
        mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"cl-N\", \"crew_ids\": []}"))
                .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"crew_ids\": [\"C-1\"]}"))
                .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/scenarios").with(viewer()).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"cl-O\", \"crew_ids\": [\"C-1\"]}"))
                .andExpect(status().isForbidden());
        roster.down = true;
        mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"cl-P\", \"crew_ids\": [\"C-1\"]}"))
                .andExpect(status().isBadGateway());
        assertThat(count("SELECT count(*) FROM ops.scenario WHERE cluster_id = 'cl-P'")).isZero();
    }

    @Test
    void anAppliedScenarioCannotBeResolvedAgain() throws Exception {
        String id = readyScenario("cl-Q", "opt-i");
        mvc.perform(approve(id, "opt-i", "k-h")).andExpect(status().isOk());
        mvc.perform(post("/api/v1/scenarios/{id}/resolve", id).with(controller("ops-anna"))).andExpect(status().isConflict());
        mvc.perform(post("/api/v1/scenarios/{id}/resolve", "sc-none").with(controller("ops-anna")))
                .andExpect(status().isNotFound());
    }
}
