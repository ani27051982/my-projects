// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.util.List;

/** GET /api/v1/scenarios/{id}: the scenario with its ranked options. */
public record ScenarioDetail(Scenario scenario, List<OptionView> options) {
}
