// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import java.util.List;

/**
 * The guard's answer: legal when no rule is broken.
 */
public record Verdict(List<Violation> violations) {

    public static final Verdict LEGAL = new Verdict(List.of());

    public Verdict {
        violations = List.copyOf(violations);
    }

    public boolean legal() {
        return violations.isEmpty();
    }

    /** Distinct violation codes, sorted, as the shared fixtures expect them. */
    public List<String> codes() {
        return violations.stream().map(Violation::code).distinct().sorted().toList();
    }
}
