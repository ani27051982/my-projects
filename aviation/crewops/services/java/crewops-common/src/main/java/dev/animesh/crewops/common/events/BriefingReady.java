// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** briefing.ready.v1: a shift briefing was written. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record BriefingReady(String eventId, Instant occurredAt, String briefingId, String shiftId, int version,
                            boolean grounded, Boolean templateFallback) implements Event {
}
