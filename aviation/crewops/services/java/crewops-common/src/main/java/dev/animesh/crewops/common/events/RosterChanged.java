// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;
import java.util.List;
import java.util.Map;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/**
 * roster.changed.v1: a committed roster change. {@code pairingCrews} names, for each pairing with a cancelled
 * or added leg, the crews who hold it after the change; such a change item itself names none.
 */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RosterChanged(String eventId, Instant occurredAt, String optionId, String scenarioId,
                            long rosterVersion, List<String> crewIds, List<Change> changes,
                            Map<String, List<String>> pairingCrews, String approvedBy) implements Event {
}
