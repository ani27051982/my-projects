// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** How a decision on a scenario ended, with the HTTP status the console gets for it. */
public enum DecisionOutcome {
    APPLIED(200), REJECTED_VERSION(409), REJECTED_GUARD(422), INVALID_PLAN(422), REJECTED(200);

    private final int httpStatus;

    DecisionOutcome(int httpStatus) {
        this.httpStatus = httpStatus;
    }

    public int httpStatus() {
        return httpStatus;
    }
}
