// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** rules.changed.v1: a new duty-rule set was approved. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RulesChanged(String eventId, Instant occurredAt, String ruleSetId, int version,
                           String approvedBy) implements Event {
}
