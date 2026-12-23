// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.controller;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.Timestamp;
import java.time.Instant;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder;

import dev.animesh.crewops.ops.service.AuditLog;
import dev.animesh.crewops.ops.support.IntegrationTestBase;

class RejectIT extends IntegrationTestBase {

    @Autowired
    AuditLog audit;

    private void scenario(String id, String status) {
        Instant now = Instant.now();
        jdbc.sql("""
                        INSERT INTO ops.scenario (scenario_id, cluster_id, risk_ids, crew_ids, status, deadline,
                                                  created_at, updated_at, version)
                        VALUES (?, ?, ARRAY['r-1'], ARRAY['C-041'], ?, ?, ?, ?, 118)""")
                .params(id, "cl-" + id, status, Timestamp.from(now.plusSeconds(60)), Timestamp.from(now),
                        Timestamp.from(now))
                .update();
        jdbc.sql("""
                        INSERT INTO ops.recovery_option (option_id, scenario_id, rank, cost, robustness, crews_changed,
                                                         changes, explanation)
                        VALUES (?, ?, 1, 10, 0.9, 1, ?::jsonb, 'plan')""")
                .params("opt-" + id, id,
                        "[{\"type\": \"RESERVE\", \"pairing_id\": \"P-1\", \"crew_id\": \"C-041\", \"other_crew_id\": \"R-1\"}]")
                .update();
    }

    private static MockHttpServletRequestBuilder reject(String id, String reason, String key) {
        MockHttpServletRequestBuilder b = post("/api/v1/scenarios/{id}/reject", id).with(controller("ops-anna"))
                .contentType(MediaType.APPLICATION_JSON)
                .content(reason == null ? "{}" : "{\"reason\": \"" + reason + "\"}");
        return key == null ? b : b.header("Idempotency-Key", key);
    }

    @Test
    void rejectingRecordsTheDecisionTheReasonAndAnAuditEventAndChangesNoRoster() throws Exception {
        scenario("sc-r1", "OPTIONS_READY");

        mvc.perform(reject("sc-r1", "Both plans strand the crew at a closed station", null))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.scenario_id").value("sc-r1"))
                .andExpect(jsonPath("$.status").value("REJECTED"))
                .andExpect(jsonPath("$.outcome").value("REJECTED"))
                .andExpect(jsonPath("$.decided_by").value("ops-anna"))
                .andExpect(jsonPath("$.replayed").value(false))
                .andExpect(jsonPath("$.scenario.status").value("REJECTED"));

        assertThat(jdbc.sql("SELECT status FROM ops.scenario WHERE scenario_id = 'sc-r1'").query(String.class).single())
                .isEqualTo("REJECTED");
        assertThat(jdbc.sql("SELECT reason FROM ops.decision WHERE scenario_id = 'sc-r1' AND outcome = 'REJECTED'"
                + " AND option_id IS NULL").query(String.class).single())
                .isEqualTo("Both plans strand the crew at a closed station");
        assertThat(count("SELECT count(*) FROM ops.audit_event WHERE action = 'SCENARIO_REJECTED' AND subject = 'sc-r1'"
                + " AND detail->>'reason' LIKE 'Both plans%'")).isOne();
        assertThat(audit.verify().valid()).isTrue();
        assertThat(roster.applied).isEmpty();

        // Decided: a second reject, or an approval, is a conflict.
        mvc.perform(reject("sc-r1", "again", null)).andExpect(status().isConflict())
                .andExpect(jsonPath("$.detail", containsString("already decided")));
        mvc.perform(post("/api/v1/scenarios/{id}/approve", "sc-r1").with(controller("ops-anna"))
                        .header("Idempotency-Key", "k-after-reject").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"option_id\": \"opt-sc-r1\"}"))
                .andExpect(status().isConflict());
    }

    @Test
    void theSameIdempotencyKeyReturnsTheFirstAnswerAndAnotherRequestWithItIs422() throws Exception {
        scenario("sc-r2", "REQUESTED");
        scenario("sc-r3", "NO_LEGAL_PLAN");

        String first = mvc.perform(reject("sc-r2", "No crew rest possible", "key-r2"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.replayed").value(false))
                .andReturn().getResponse().getContentAsString();
        String decision = dev.animesh.crewops.common.events.EventJson.mapper().readTree(first).get("decision_id").asString();

        mvc.perform(reject("sc-r2", "No crew rest possible", "key-r2"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.replayed").value(true))
                .andExpect(jsonPath("$.decision_id").value(decision));
        assertThat(count("SELECT count(*) FROM ops.decision WHERE scenario_id = 'sc-r2'")).isOne();

        // Same key, different request: 422 (draft 09), whether reject or approve.
        mvc.perform(reject("sc-r2", "another reason", "key-r2")).andExpect(status().isUnprocessableContent());
        mvc.perform(reject("sc-r3", "No crew rest possible", "key-r2")).andExpect(status().isUnprocessableContent());
        mvc.perform(post("/api/v1/scenarios/{id}/approve", "sc-r2").with(controller("ops-anna"))
                        .header("Idempotency-Key", "key-r2").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"option_id\": \"opt-sc-r2\"}"))
                .andExpect(status().isUnprocessableContent());

        // A scenario without plans (NO_LEGAL_PLAN) can be rejected too.
        mvc.perform(reject("sc-r3", "Escalated to the duty manager", "key-r3")).andExpect(status().isOk());
    }

    @Test
    void anApprovalKeyReusedForAnotherOptionIs422() throws Exception {
        scenario("sc-r4", "OPTIONS_READY");
        mvc.perform(post("/api/v1/scenarios/{id}/approve", "sc-r4").with(controller("ops-anna"))
                        .header("Idempotency-Key", "key-r4").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"option_id\": \"opt-sc-r4\"}"))
                .andExpect(status().isOk());
        mvc.perform(post("/api/v1/scenarios/{id}/approve", "sc-r4").with(controller("ops-anna"))
                        .header("Idempotency-Key", "key-r4").contentType(MediaType.APPLICATION_JSON)
                        .content("{\"option_id\": \"opt-other\"}"))
                .andExpect(status().isUnprocessableContent());
    }

    @Test
    void approvalsKeepWorkingWhileRedisIsDown() throws Exception {
        scenario("sc-r6", "OPTIONS_READY");
        REDIS.getDockerClient().pauseContainerCmd(REDIS.getContainerId()).exec();
        try {
            mvc.perform(post("/api/v1/scenarios/{id}/approve", "sc-r6").with(controller("ops-anna"))
                            .header("Idempotency-Key", "key-r6").contentType(MediaType.APPLICATION_JSON)
                            .content("{\"option_id\": \"opt-sc-r6\"}"))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.outcome").value("APPLIED"));
        } finally {
            REDIS.getDockerClient().unpauseContainerCmd(REDIS.getContainerId()).exec();
        }
    }

    @Test
    void reasonRoleAndScenarioAreChecked() throws Exception {
        scenario("sc-r5", "OPTIONS_READY");
        mvc.perform(reject("sc-r5", null, null)).andExpect(status().isBadRequest());
        mvc.perform(reject("sc-r5", "   ", null)).andExpect(status().isBadRequest());
        mvc.perform(reject("sc-r5", "x".repeat(501), null)).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.detail", containsString("500")));
        mvc.perform(reject("sc-none", "reason", null)).andExpect(status().isNotFound());
        mvc.perform(post("/api/v1/scenarios/{id}/reject", "sc-r5").with(viewer())
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\": \"no\"}"))
                .andExpect(status().isForbidden());
        jdbc.sql("UPDATE ops.scenario SET status = 'APPLIED' WHERE scenario_id = 'sc-r5'").update();
        mvc.perform(reject("sc-r5", "too late", null)).andExpect(status().isConflict());
    }
}
