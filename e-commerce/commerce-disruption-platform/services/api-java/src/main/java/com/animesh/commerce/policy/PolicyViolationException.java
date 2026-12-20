// Author: Animesh Kumar Dubey
package com.animesh.commerce.policy;

import java.util.List;

/** The approval broke one or more policy rules; the violations are safe to show to the approver. */
public class PolicyViolationException extends RuntimeException {
    private final List<String> violations;

    public PolicyViolationException(List<String> violations) {
        super("Policy check failed");
        this.violations = List.copyOf(violations);
    }

    public List<String> getViolations() {
        return violations;
    }
}
