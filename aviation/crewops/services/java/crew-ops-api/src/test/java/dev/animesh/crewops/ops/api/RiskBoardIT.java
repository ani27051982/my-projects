// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.ops.support.IntegrationTestBase;

class RiskBoardIT extends IntegrationTestBase {

    private static final String BOARD = """
            {"run_id": "run-7", "generated_at": "%s", "threshold": 0.6,
             "items": [{"risk_id": "r-1", "crew_id": "C-041", "type": "DUTY_BREACH", "probability": 0.82,
                        "pairing_id": "P-0412", "cluster_id": "cl-1"}]}""";

    @Test
    void emptyRedisGivesAStaleEmptyBoard() throws Exception {
        mvc.perform(get("/api/v1/risks").with(viewer()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.stale").value(true))
                .andExpect(jsonPath("$.items.length()").value(0));
    }

    private static String board(Duration age) {
        return BOARD.formatted(Instant.now().minus(age));
    }

    /** A board stays in Redis for two hours; after one 15-minute cycle and the run's budget it is no longer fresh. */
    @Test
    void aBoardThatMissedItsNextRunIsShownAsStaleWithItsItems() throws Exception {
        redis.opsForValue().set("risk:latest", "run-7");
        redis.opsForValue().set("risk:board:run-7", board(Duration.ofMinutes(19)));
        mvc.perform(get("/api/v1/risks").with(viewer())).andExpect(jsonPath("$.stale").value(false));
        redis.opsForValue().set("risk:board:run-7", board(Duration.ofMinutes(40)));
        mvc.perform(get("/api/v1/risks").with(viewer()))
                .andExpect(jsonPath("$.stale").value(true))
                .andExpect(jsonPath("$.items[0].crew_id").value("C-041"));
    }

    @Test
    void readsTheLatestBoard() throws Exception {
        redis.opsForValue().set("risk:latest", "run-7");
        redis.opsForValue().set("risk:board:run-7", board(Duration.ZERO));
        mvc.perform(get("/api/v1/risks").with(viewer()))
                .andExpect(jsonPath("$.stale").value(false))
                .andExpect(jsonPath("$.run_id").value("run-7"))
                .andExpect(jsonPath("$.threshold").value(0.6))
                .andExpect(jsonPath("$.items[0].crew_id").value("C-041"));

        redis.opsForValue().set("risk:latest", "\"run-7\"");
        mvc.perform(get("/api/v1/risks").with(viewer())).andExpect(jsonPath("$.run_id").value("run-7"));

        redis.opsForValue().set("risk:board:run-7", "{}");
        mvc.perform(get("/api/v1/risks").with(viewer()))
                .andExpect(jsonPath("$.stale").value(true))
                .andExpect(jsonPath("$.items.length()").value(0));
    }

    @Test
    void missingOrBrokenBoardsAreStale() throws Exception {
        redis.opsForValue().set("risk:latest", "run-8");
        mvc.perform(get("/api/v1/risks").with(viewer())).andExpect(jsonPath("$.stale").value(true));
        redis.opsForValue().set("risk:board:run-8", "{broken");
        mvc.perform(get("/api/v1/risks").with(viewer())).andExpect(jsonPath("$.stale").value(true));
        redis.opsForValue().set("risk:latest", " ");
        mvc.perform(get("/api/v1/risks").with(viewer())).andExpect(jsonPath("$.stale").value(true));
        mvc.perform(get("/api/v1/risks")).andExpect(status().isUnauthorized());
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk());
    }
}
