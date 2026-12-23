// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.controller;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;

import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.web.LoadShedFilter;

/** The shedder in the running service: with no room left, reads and writes go, decisions stay. */
class LoadSheddingIT extends IntegrationTestBase {

    @Autowired
    LoadShedFilter shedder;

    @AfterEach
    void restoreLimits() {
        shedder.limits(48, 96);
    }

    @Test
    void readsCarryTheStandardHeadersWhileThereIsRoom() throws Exception {
        mvc.perform(get("/api/v1/scenarios").with(viewer()))
                .andExpect(status().isOk())
                .andExpect(header().string("RateLimit-Policy", "\"reads\";q=48;qu=\"concurrent-requests\""))
                .andExpect(header().string("RateLimit", "\"reads\";r=47"))
                .andExpect(header().exists("X-Correlation-Id"));
    }

    @Test
    void overloadedItShedsReadsAndWritesButNotDecisions() throws Exception {
        shedder.limits(0, 0);
        mvc.perform(get("/api/v1/risks").with(viewer()))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().string("Retry-After", "2"))
                .andExpect(jsonPath("$.priority").value("LOW"));
        mvc.perform(post("/api/v1/scenarios").with(controller("ops-anna")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"cluster_id\": \"c-shed\", \"crew_ids\": [\"C-1\"]}"))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.priority").value("NORMAL"));
        // The decision reaches the service (404: no such scenario), it is not shed.
        mvc.perform(post("/api/v1/scenarios/{id}/reject", "sc-missing").with(controller("ops-anna"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"reason\": \"no\"}"))
                .andExpect(status().isNotFound());
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
    }
}
