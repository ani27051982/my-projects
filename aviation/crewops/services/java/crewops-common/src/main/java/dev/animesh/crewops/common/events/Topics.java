// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

/**
 * Kafka topic names; each one has a JSON Schema with the same name in contracts/events.
 */
public final class Topics {

    public static final String RISK_ITEMS = "risk.items.v1";
    public static final String RECOVERY_REQUESTED = "recovery.requested.v1";
    public static final String RECOVERY_OPTIONS = "recovery.options.v1";
    public static final String ROSTER_CHANGED = "roster.changed.v1";
    public static final String RULES_CHANGED = "rules.changed.v1";
    public static final String BRIEFING_READY = "briefing.ready.v1";

    private Topics() {
    }
}
