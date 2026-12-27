// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;
import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** recovery.options.v1: the solver's ranked plans and the roster version of the request they answer. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RecoveryOptions(String eventId, Instant occurredAt, String scenarioId, Long rosterVersion, String status,
                              Boolean provenOptimal, Double solveSeconds, List<String> bindingRules,
                              List<RecoveryOption> options) implements Event {

    public boolean hasPlan() {
        return ("OPTIMAL".equals(status) || "FEASIBLE".equals(status)) && options != null && !options.isEmpty();
    }

    /** No plan for lack of time or data; {@code binding_rules} may say which. It says nothing about the duty rules. */
    public boolean undecided() {
        return "TIMEOUT_NO_PLAN".equals(status);
    }
}
