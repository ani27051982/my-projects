// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.time.Instant;
import java.util.List;

/**
 * A recovery scenario for one risk cluster. {@code rosterVersion} is the roster version the solver
 * was asked to plan against (stored in ops.scenario.version) and is sent as expected_version when
 * an option is approved.
 */
public record Scenario(String scenarioId, String clusterId, List<String> riskIds, List<String> crewIds,
                       ScenarioStatus status, Instant deadline, Instant createdAt, Instant updatedAt,
                       long rosterVersion) {
}
