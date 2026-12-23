// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;
import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** recovery.requested.v1: asks the solver for plans. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RecoveryRequested(String eventId, Instant occurredAt, String scenarioId, String clusterId,
                                List<String> riskIds, List<String> crewIds, int deadlineS,
                                long rosterVersion) implements Event {
}
