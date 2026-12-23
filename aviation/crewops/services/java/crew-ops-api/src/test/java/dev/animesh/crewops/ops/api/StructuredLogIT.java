// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.controller;
import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.sql.Timestamp;
import java.time.Instant;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.springframework.boot.test.system.CapturedOutput;
import org.springframework.boot.test.system.OutputCaptureExtension;
import org.springframework.http.MediaType;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.ops.support.IntegrationTestBase;

/** Log lines are one JSON object each and carry the trace id and the request's correlation id. */
@ExtendWith(OutputCaptureExtension.class)
class StructuredLogIT extends IntegrationTestBase {

    @Test
    void aDecisionLogLineCarriesTraceIdAndCorrelationId(CapturedOutput output) throws Exception {
        Instant now = Instant.now();
        jdbc.sql("""
                        INSERT INTO ops.scenario (scenario_id, cluster_id, risk_ids, crew_ids, status, deadline,
                                                  created_at, updated_at, version)
                        VALUES ('sc-log', 'cl-log', ARRAY['r-1'], ARRAY['C-1'], 'OPTIONS_READY', ?, ?, ?, 118)""")
                .params(Timestamp.from(now.plusSeconds(60)), Timestamp.from(now), Timestamp.from(now)).update();

        mvc.perform(post("/api/v1/scenarios/{id}/reject", "sc-log").with(controller("ops-anna"))
                        .header("X-Correlation-Id", "corr-log-1")
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\": \"weather\"}"))
                .andExpect(status().isOk())
                .andExpect(header().string("X-Correlation-Id", "corr-log-1"));

        JsonNode line = output.getOut().lines()
                .filter(l -> l.startsWith("{") && l.contains("scenario rejected"))
                .map(l -> EventJson.mapper().readTree(l))
                .findFirst().orElseThrow(() -> new AssertionError("no JSON log line for the rejection:\n" + output));
        assertThat(line.path("correlation_id").asString()).isEqualTo("corr-log-1");
        assertThat(line.path("trace_id").asString()).matches("[0-9a-f]{32}");
        assertThat(line.path("scenario_id").asString()).isEqualTo("sc-log");
        assertThat(line.path("log").path("level").asString()).isEqualTo("INFO");
        assertThat(line.path("service").path("name").asString()).isEqualTo("crew-ops-api");
    }
}
