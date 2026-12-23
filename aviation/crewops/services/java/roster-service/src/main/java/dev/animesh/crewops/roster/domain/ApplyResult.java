// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

import java.util.List;

/** Outcome of apply or check. */
public sealed interface ApplyResult {

    /** 200. For check, {@code rosterVersion} is the version that was checked against. */
    record Applied(long rosterVersion) implements ApplyResult {
    }

    /** 409: the roster moved since the plan was made. */
    record VersionConflict(long currentVersion) implements ApplyResult {
    }

    /** 422: the legality guard said no. */
    record GuardRejected(List<CrewViolation> violations) implements ApplyResult {
    }
}
