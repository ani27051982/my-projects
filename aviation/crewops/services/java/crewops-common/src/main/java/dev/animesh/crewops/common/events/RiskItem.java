// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.util.List;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/**
 * An item of risk.items.v1 and of the Redis risk board.
 */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record RiskItem(String riskId, String crewId, String type, double probability, String pairingId,
                       List<String> legIds, String clusterId) {
}
