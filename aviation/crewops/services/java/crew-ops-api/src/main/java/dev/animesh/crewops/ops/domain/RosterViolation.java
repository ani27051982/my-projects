// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** A legality-guard violation reported by roster-service. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
public record RosterViolation(String crewId, String code, String detail) {
}
