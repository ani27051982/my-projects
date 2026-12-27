// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.util.List;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.ops.domain.RosterViolation;

/** roster-service as seen from crew-ops-api (contracts/roster-api.md). */
public interface RosterGateway {

    long currentVersion();

    ApplyResponse apply(ApplyCommand command);

    record ApplyCommand(String optionId, String scenarioId, long expectedVersion, String approvedBy,
                        List<Change> changes) {
    }

    sealed interface ApplyResponse {
        record Applied(long rosterVersion) implements ApplyResponse {
        }

        record VersionMoved(long currentVersion) implements ApplyResponse {
        }

        /** The plan does not fit the roster as it is, e.g. a crew no longer holds the pairing (400). */
        record InvalidPlan(String reason) implements ApplyResponse {
        }

        record GuardFailed(List<RosterViolation> violations) implements ApplyResponse {
        }
    }
}
