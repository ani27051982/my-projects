// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.util.List;

import dev.animesh.crewops.common.events.Change;

/** A stored recovery option (ops.recovery_option). */
public record OptionView(String optionId, String scenarioId, int rank, double cost, double robustness,
                         int crewsChanged, List<Change> changes, String explanation) {
}
