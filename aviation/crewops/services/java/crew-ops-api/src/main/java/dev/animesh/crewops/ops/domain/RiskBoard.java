// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.util.List;

import dev.animesh.crewops.common.events.RiskItem;

/** The latest risk board from Redis; {@code stale} when it is older than one risk cycle or Redis had nothing usable. */
public record RiskBoard(String runId, String generatedAt, Double threshold, List<RiskItem> items, boolean stale) {

    public static RiskBoard empty() {
        return new RiskBoard(null, null, null, List.of(), true);
    }
}
