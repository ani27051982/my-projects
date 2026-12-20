// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import java.util.Map;
import java.util.Set;

/**
 * Advisory ML view of one event from the agent service: zero-shot urgency and category, and how unusual
 * the event looks against the tenant's recent stream. It never changes routing, approvals or policy.
 */
public record EventAssessment(String urgency, String category, boolean categoryMatchesDeclared,
                              double anomalyScore, boolean anomalous, String assessedBy) {
    private static final Set<String> URGENCY = Set.of("urgent", "routine", "informational");
    private static final Set<String> CATEGORY =
            Set.of("supplier_delay", "carrier_outage", "warehouse_backlog", "inventory_shortage", "other");

    /** Reads the agent service response; returns null when it does not have the expected shape. */
    static EventAssessment fromResponse(Map<String, Object> body) {
        if (!(body.get("triage") instanceof Map<?, ?> triage) || !(body.get("anomaly") instanceof Map<?, ?> anomaly)) {
            return null;
        }
        Object urgency = triage.get("urgency");
        Object category = triage.get("category");
        Object matches = triage.get("category_matches_declared");
        Object score = anomaly.get("score");
        Object flagged = anomaly.get("is_anomaly");
        if (!(urgency instanceof String u) || !URGENCY.contains(u) || !(category instanceof String c)
                || !CATEGORY.contains(c) || !(matches instanceof Boolean m) || !(score instanceof Number s)
                || !(flagged instanceof Boolean f) || !Double.isFinite(s.doubleValue())) {
            return null;
        }
        String model = triage.get("model") + " + " + anomaly.get("model");
        return new EventAssessment(u, c, m, Math.max(0.0, Math.min(1.0, s.doubleValue())), f,
                model.length() > 200 ? model.substring(0, 200) : model);
    }
}
