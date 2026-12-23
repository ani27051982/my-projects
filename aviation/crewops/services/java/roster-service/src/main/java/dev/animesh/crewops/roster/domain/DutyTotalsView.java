// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

import java.time.OffsetDateTime;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** Value of Redis key crew:duty:{crewId} (redis-keys.md) and of GET /crews/{id}/duty. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.ALWAYS)
public record DutyTotalsView(String crewId,
                             @JsonProperty("fdp_hours_168h") double fdpHours168h,
                             @JsonProperty("flight_hours_672h") double flightHours672h,
                             OffsetDateTime lastRelease, long rosterVersion) {
}
