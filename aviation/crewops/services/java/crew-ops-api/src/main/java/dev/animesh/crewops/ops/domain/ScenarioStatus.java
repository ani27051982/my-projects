// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

public enum ScenarioStatus {
    REQUESTED, OPTIONS_READY, NO_LEGAL_PLAN, APPLIED, REJECTED;

    public boolean open() {
        return this == REQUESTED || this == OPTIONS_READY;
    }
}
