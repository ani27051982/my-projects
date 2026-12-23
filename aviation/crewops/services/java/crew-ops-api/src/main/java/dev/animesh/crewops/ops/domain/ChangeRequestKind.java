// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** What a change request promotes, and which role may approve it. */
public enum ChangeRequestKind {
    RULE_SET("rules-owner"), MODEL_PROMOTION("ml-owner");

    private final String approverRole;

    ChangeRequestKind(String approverRole) {
        this.approverRole = approverRole;
    }

    public String approverRole() {
        return approverRole;
    }
}
