// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;

import dev.animesh.crewops.ops.service.ModelRegistry;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.Users;

/** The champion endpoint with its MLflow fallback, and breaker state on actuator. */
class ResilienceIT extends IntegrationTestBase {

    @Autowired
    ModelRegistry models;

    @Autowired
    CircuitBreakerRegistry breakers;

    @AfterEach
    void closeBreakers() {
        breakers.getAllCircuitBreakers().forEach(CircuitBreaker::reset);
    }

    @Test
    void theChampionIsLiveThenLastKnownWhileMlflowIsDown() throws Exception {
        models.promote("delay-forecaster", "7");
        mvc.perform(get("/api/v1/models/delay-forecaster/champion").with(Users.viewer()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.version").value("7"))
                .andExpect(jsonPath("$.source").value("LIVE"));

        mlflow.fail = true;
        mvc.perform(get("/api/v1/models/delay-forecaster/champion").with(Users.viewer()))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.version").value("7"))
                .andExpect(jsonPath("$.source").value("LAST_KNOWN"));
        mvc.perform(get("/api/v1/models/unknown-model/champion").with(Users.viewer()))
                .andExpect(status().isServiceUnavailable())
                .andExpect(header().string("Retry-After", "10"));
    }

    @Test
    void breakerStateIsOnActuator() throws Exception {
        mvc.perform(get("/actuator/prometheus"))
                .andExpect(status().isOk())
                .andExpect(content().string(org.hamcrest.Matchers.containsString(
                        "resilience4j_circuitbreaker_state")))
                .andExpect(content().string(org.hamcrest.Matchers.containsString("name=\"roster-service\"")))
                .andExpect(content().string(org.hamcrest.Matchers.containsString("resilience4j_bulkhead")))
                .andExpect(content().string(org.hamcrest.Matchers.containsString(
                        "outcome=\"dlq\",service=\"crew-ops-api\",topic=\"risk.items.v1\"")))
                .andExpect(content().string(org.hamcrest.Matchers.containsString(
                        "outcome=\"dlq\",service=\"crew-ops-api\",topic=\"recovery.options.v1\"")))
                .andExpect(content().string(org.hamcrest.Matchers.containsString(
                        "outcome=\"dlq\",service=\"crew-ops-api\",topic=\"briefing.ready.v1\"")));
        mvc.perform(get("/actuator/circuitbreakers"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.circuit_breakers['roster-service'].state").value("CLOSED"))
                .andExpect(jsonPath("$.circuit_breakers.mlflow.state").value("CLOSED"));
    }
}
