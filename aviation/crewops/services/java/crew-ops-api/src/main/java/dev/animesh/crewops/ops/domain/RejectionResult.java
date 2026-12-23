// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/**
 * Answer to POST /api/v1/scenarios/{id}/reject: every plan of the scenario was turned down and no
 * roster change was made. {@code scenarioId} and {@code status} sit at the top level so the answer
 * reads like the scenario itself; {@code scenario} is the full scenario after the decision.
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
public record RejectionResult(String decisionId, String scenarioId, ScenarioStatus status, DecisionOutcome outcome,
                              String reason, String decidedBy, boolean replayed, Scenario scenario) {
}
