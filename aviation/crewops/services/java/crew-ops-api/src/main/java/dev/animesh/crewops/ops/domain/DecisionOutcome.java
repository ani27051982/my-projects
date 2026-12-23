// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

public enum DecisionOutcome {
    APPLIED(200), REJECTED_VERSION(409), REJECTED_GUARD(422);

    private final int httpStatus;

    DecisionOutcome(int httpStatus) {
        this.httpStatus = httpStatus;
    }

    public int httpStatus() {
        return httpStatus;
    }
}
