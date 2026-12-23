// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import java.time.Instant;

/**
 * Fields every CrewOps event carries.
 */
public sealed interface Event permits RiskItemsEvent, RecoveryRequested, RecoveryOptions, RosterChanged,
        RulesChanged, BriefingReady {

    String eventId();

    Instant occurredAt();
}
