// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;
import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** risk.items.v1: crews above the risk threshold. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RiskItemsEvent(String eventId, Instant occurredAt, String runId, double threshold,
                             List<RiskItem> items) implements Event {
}
