// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.controller;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MvcResult;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RecoveryOption;
import dev.animesh.crewops.common.events.RiskItem;
import dev.animesh.crewops.common.events.RiskItemsEvent;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyResponse;
import dev.animesh.crewops.ops.domain.RosterViolation;
import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.support.IntegrationTestBase;

/** Asking for plans again, answers that come late or never, and decisions that overlap. */
class ScenarioResolveIT extends IntegrationTestBase {

    private String open(String cluster) throws Exception {
        String body = mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"%s\", \"crew_ids\": [\"C-041\"]}".formatted(cluster)))
                .andExpect(status().isCreated()).andReturn().getResponse().getContentAsString();
        return EventJson.mapper().readTree(body).get("scenario_id").asString();
    }

    /** One plan per reserve, with the ids the solver gives them. */
    private void answer(String scenarioId, long rosterVersion, String solve, String... reserves) throws Exception {
        List<RecoveryOption> plans = new java.util.ArrayList<>();
        for (String reserve : reserves) {
            plans.add(new RecoveryOption(optionId(scenarioId, rosterVersion, solve, plans.size() + 1), plans.size() + 1,
                    100, 0.9, 2, List.of(Change.reserve("P-0412", "C-041", reserve)), "plan with " + reserve));
        }
        String json = EventJson.write(java.util.Map.of("event_id", "e-" + solve, "occurred_at", Instant.now().toString(),
                "scenario_id", scenarioId, "roster_version", rosterVersion, "status", "OPTIMAL", "options", plans));
        assertThat(ContractFiles.validateEvent(Topics.RECOVERY_OPTIONS, json)).isEmpty();
        publish(Topics.RECOVERY_OPTIONS, scenarioId, json);
    }

    private static String optionId(String scenarioId, long rosterVersion, String solve, int n) {
        return "%s-v%d-%s-opt%d".formatted(scenarioId, rosterVersion, solve, n);
    }

    private String ready(String cluster) throws Exception {
        String id = open(cluster);
        answer(id, 118, "aaaa0001", "R-007", "R-009");
        awaitStatus(id, "OPTIONS_READY");
        return id;
    }

    private String statusOf(String scenarioId) {
        return jdbc.sql("SELECT status FROM ops.scenario WHERE scenario_id = ?").param(scenarioId)
                .query(String.class).single();
    }

    private void awaitStatus(String scenarioId, String status) {
        await().atMost(Duration.ofSeconds(30)).until(() -> statusOf(scenarioId).equals(status));
    }

    private static MockHttpServletRequestBuilder approve(String scenarioId, String optionId, String key) {
        return post("/api/v1/scenarios/{id}/approve", scenarioId).with(controller("ops-anna"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"option_id\": \"" + optionId + "\"}")
                .header("Idempotency-Key", key);
    }

    private static MockHttpServletRequestBuilder reject(String scenarioId) {
        return post("/api/v1/scenarios/{id}/reject", scenarioId).with(controller("ops-bob"))
                .contentType(MediaType.APPLICATION_JSON).content("{\"reason\": \"weather is clearing\"}");
    }

    private static MockHttpServletRequestBuilder resolve(String scenarioId) {
        return post("/api/v1/scenarios/{id}/resolve", scenarioId).with(controller("ops-anna"));
    }

    @Test
    void newPlansTakeThePlaceOfTheOldOnesAndAreWhatGetsApplied() throws Exception {
        String id = ready("cl-R1");
        String old = optionId(id, 118, "aaaa0001", 1);
        roster.next.set(new ApplyResponse.VersionMoved(120));
        mvc.perform(approve(id, old, "r1-a")).andExpect(status().isConflict());
        roster.next.set(null);
        roster.version.set(120);
        mvc.perform(resolve(id)).andExpect(status().isOk()).andExpect(jsonPath("$.roster_version").value(120));

        // A second answer for the version before the re-solve is too late to count.
        answer(id, 118, "aaaa0002", "R-010");
        answer(id, 120, "bbbb0001", "R-008");
        awaitStatus(id, "OPTIONS_READY");

        mvc.perform(get("/api/v1/scenarios/{id}", id).with(viewer()))
                .andExpect(jsonPath("$.options.length()").value(1))
                .andExpect(jsonPath("$.options[0].changes[0].other_crew_id").value("R-008"));
        mvc.perform(approve(id, old, "r1-b")).andExpect(status().isNotFound());
        roster.applied.clear();
        mvc.perform(approve(id, optionId(id, 120, "bbbb0001", 1), "r1-c")).andExpect(status().isOk());
        assertThat(roster.applied).singleElement().satisfies(c -> {
            assertThat(c.expectedVersion()).isEqualTo(120);
            assertThat(c.changes()).containsExactly(Change.reserve("P-0412", "C-041", "R-008"));
        });
        // The refused decision still names the plan it was about.
        assertThat(count("SELECT count(*) FROM ops.decision WHERE option_id = ? AND outcome = 'REJECTED_VERSION'", old))
                .isOne();
    }

    @Test
    void theSameAnswerTwiceChangesNothing() throws Exception {
        String id = ready("cl-R2");
        roster.next.set(new ApplyResponse.GuardFailed(List.of(new RosterViolation("R-007", "MIN_REST", "rest 8.50 h"))));
        mvc.perform(approve(id, optionId(id, 118, "aaaa0001", 1), "r2-a")).andExpect(status().isUnprocessableContent());

        answer(id, 118, "aaaa0001", "R-007", "R-009");
        await().atMost(Duration.ofSeconds(30)).until(() -> count(
                "SELECT count(*) FROM ops.audit_event WHERE action = 'OPTIONS_RECEIVED' AND subject = ?", id) == 2);
        mvc.perform(get("/api/v1/scenarios/{id}", id).with(viewer())).andExpect(jsonPath("$.options.length()").value(2));
    }

    @Test
    void aScenarioTheSolverNeverAnswersExpiresAndCanBeAskedAgain() throws Exception {
        String id = open("cl-R3");
        jdbc.sql("UPDATE ops.scenario SET deadline = now() - interval '10 minutes' WHERE scenario_id = ?").param(id).update();
        awaitStatus(id, "EXPIRED");
        assertThat(count("SELECT count(*) FROM ops.audit_event WHERE action = 'SCENARIO_EXPIRED' AND subject = ?", id)).isOne();
        mvc.perform(resolve(id)).andExpect(status().isOk()).andExpect(jsonPath("$.status").value("REQUESTED"));
    }

    /** "No forecast" and "out of time" say nothing about the rules: the next risk run may open the cluster again. */
    @Test
    void anAnswerWithoutAPlanForLackOfTimeOrDataIsNotNoLegalPlan() throws Exception {
        risks("run-t0", "cl-R10", "C-041");
        awaitOpened("cl-R10", 1);
        String id = jdbc.sql("SELECT scenario_id FROM ops.scenario WHERE cluster_id = 'cl-R10'").query(String.class).single();
        noPlan(id, "TIMEOUT_NO_PLAN", "NO_FORECAST");
        awaitStatus(id, "EXPIRED");
        assertThat(jdbc.sql("SELECT detail->'binding_rules'->>0 FROM ops.audit_event "
                        + "WHERE action = 'OPTIONS_RECEIVED' AND subject = ?").param(id).query(String.class).single())
                .isEqualTo("NO_FORECAST");

        risks("run-t1", "cl-R10", "C-041");
        awaitOpened("cl-R10", 2);
        String second = jdbc.sql("SELECT scenario_id FROM ops.scenario WHERE cluster_id = 'cl-R10' AND status = 'REQUESTED'")
                .query(String.class).single();
        noPlan(second, "NO_LEGAL_PLAN", "MIN_REST");
        awaitStatus(second, "NO_LEGAL_PLAN");
    }

    private void noPlan(String scenarioId, String status, String rule) throws Exception {
        String json = EventJson.write(java.util.Map.of("event_id", "e-" + scenarioId, "occurred_at", Instant.now().toString(),
                "scenario_id", scenarioId, "roster_version", 118, "status", status, "binding_rules", List.of(rule),
                "options", List.of()));
        assertThat(ContractFiles.validateEvent(Topics.RECOVERY_OPTIONS, json)).isEmpty();
        publish(Topics.RECOVERY_OPTIONS, scenarioId, json);
    }

    @Test
    void whileAPlanIsBeingAppliedTheScenarioCannotBeRejectedSolvedAgainOrApprovedTwice() throws Exception {
        String id = ready("cl-R4");
        String plan = optionId(id, 118, "aaaa0001", 1);
        List<Integer> answers = new java.util.concurrent.CopyOnWriteArrayList<>();
        roster.beforeApply.set(() -> {
            for (var request : List.of(reject(id), resolve(id), approve(id, plan, "r4-other"))) {
                try {
                    answers.add(mvc.perform(request).andReturn().getResponse().getStatus());
                } catch (Exception e) {
                    throw new IllegalStateException(e);
                }
            }
        });
        mvc.perform(approve(id, plan, "r4-a")).andExpect(status().isOk());
        assertThat(answers).containsExactly(409, 409, 409);
        assertThat(statusOf(id)).isEqualTo("APPLIED");
        assertThat(jdbc.sql("SELECT outcome FROM ops.decision WHERE scenario_id = ?").param(id).query(String.class).list())
                .containsExactly("APPLIED");
        assertThat(roster.applied).hasSize(1);
    }

    @Test
    void anApprovalThatGotNoAnswerCanBeRepeated() throws Exception {
        String id = ready("cl-R5");
        String plan = optionId(id, 118, "aaaa0001", 1);
        AtomicInteger calls = new AtomicInteger();
        roster.beforeApply.set(() -> {
            if (calls.incrementAndGet() == 1) {
                throw new UpstreamException("roster-service did not answer in time");
            }
        });
        mvc.perform(approve(id, plan, "r5")).andExpect(status().isBadGateway());
        assertThat(statusOf(id)).isEqualTo("OPTIONS_READY");
        mvc.perform(approve(id, plan, "r5")).andExpect(status().isOk());
    }

    @Test
    void anApprovalCutOffHalfwayIsOpenedAgain() throws Exception {
        String id = ready("cl-R6");
        jdbc.sql("UPDATE ops.scenario SET status = 'APPLYING', updated_at = now() - interval '10 minutes' WHERE scenario_id = ?")
                .param(id).update();
        awaitStatus(id, "OPTIONS_READY");
        mvc.perform(approve(id, optionId(id, 118, "aaaa0001", 1), "r6")).andExpect(status().isOk());
    }

    @Test
    void aRejectedClusterIsNotOpenedAgainForTheSameCrewsAndRoster() throws Exception {
        String id = ready("cl-R7");
        mvc.perform(reject(id)).andExpect(status().isOk());

        risks("run-1", "cl-R7", "C-041");
        risks("run-1", "cl-R7-marker1", "C-041");
        awaitOpened("cl-R7-marker1", 1);
        assertThat(opened("cl-R7")).as("same crews, same roster").isEqualTo(1);

        risks("run-2", "cl-R7", "C-041", "C-042");
        awaitOpened("cl-R7", 2);

        jdbc.sql("UPDATE ops.scenario SET status = 'NO_LEGAL_PLAN' WHERE cluster_id = 'cl-R7'").update();
        roster.version.set(119);
        risks("run-3", "cl-R7", "C-041");
        awaitOpened("cl-R7", 3);
    }

    @Test
    void aPlanTheRosterCannotReadIsAnAnswerNotAnOutage() throws Exception {
        String id = ready("cl-R8");
        roster.next.set(new ApplyResponse.InvalidPlan("C-041 does not hold pairing P-0412"));
        mvc.perform(approve(id, optionId(id, 118, "aaaa0001", 1), "r8"))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.outcome").value("INVALID_PLAN"))
                .andExpect(jsonPath("$.reason").value("C-041 does not hold pairing P-0412"))
                .andExpect(jsonPath("$.resolve_required").value(true));
        assertThat(statusOf(id)).isEqualTo("OPTIONS_READY");
    }

    /** The console's fallback for the live socket: without this event its risk board would stand still. */
    @Test
    void aRiskRunShowsOnTheEventStream() throws Exception {
        MvcResult sse = mvc.perform(get("/api/v1/stream").with(viewer())).andReturn();
        risks("run-sse", "cl-R9", "C-041");
        await().atMost(Duration.ofSeconds(30)).until(() -> sse.getResponse().getContentAsString().contains("event:risk"));
        assertThat(sse.getResponse().getContentAsString()).contains("\"run_id\":\"run-sse\"");
    }

    private void risks(String run, String cluster, String... crews) throws Exception {
        List<RiskItem> items = java.util.Arrays.stream(crews)
                .map(c -> new RiskItem("r-" + c, c, "DUTY_BREACH", 0.9, "P-0412", null, cluster)).toList();
        publish(Topics.RISK_ITEMS, run, EventJson.write(new RiskItemsEvent("ev-" + run + cluster, Instant.now(), run, 0.6, items)));
    }

    private long opened(String cluster) {
        return count("SELECT count(*) FROM ops.scenario WHERE cluster_id = ?", cluster);
    }

    private void awaitOpened(String cluster, int times) {
        await().atMost(Duration.ofSeconds(30)).until(() -> opened(cluster) == times);
    }
}
