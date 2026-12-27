// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

public enum ScenarioStatus {
    /** The solver was asked. */
    REQUESTED,
    /** Its plans wait for a decision. */
    OPTIONS_READY,
    /** An approved plan is on its way to roster-service; nothing else may decide the scenario now. */
    APPLYING,
    NO_LEGAL_PLAN,
    /** The solver did not answer in time, or had no time or no data to find a plan. */
    EXPIRED,
    APPLIED,
    REJECTED;

    /** The solver's answer is welcome: the first one, or the same one delivered again. */
    public boolean awaitsPlans() {
        return this == REQUESTED || this == OPTIONS_READY;
    }
}
