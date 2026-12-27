// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/**
 * Answer to POST /api/v1/scenarios/{id}/approve. {@code resolveRequired} tells the console to ask
 * for new plans because the roster moved or no longer fits the plan; {@code reason} says what did not fit.
 */
@JsonInclude(JsonInclude.Include.NON_NULL)
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
public record ApprovalResult(String decisionId, String scenarioId, String optionId, DecisionOutcome outcome,
                             Long rosterVersion, Long currentVersion, List<RosterViolation> violations,
                             String reason, boolean resolveRequired, boolean replayed) {

    public ApprovalResult asReplay() {
        return new ApprovalResult(decisionId, scenarioId, optionId, outcome, rosterVersion, currentVersion,
                violations, reason, resolveRequired, true);
    }
}
