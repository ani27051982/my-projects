// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/** One ranked plan inside recovery.options.v1. */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RecoveryOption(String optionId, int rank, double cost, double robustness, Integer crewsChanged,
                             List<Change> changes, String explanation) {
}
