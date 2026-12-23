// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.events;

import com.fasterxml.jackson.annotation.JsonInclude;
import tools.jackson.databind.PropertyNamingStrategies;
import tools.jackson.databind.annotation.JsonNaming;

/**
 * One change item. Which fields are set depends on {@link ChangeType}.
 */
@JsonNaming(PropertyNamingStrategies.SnakeCaseStrategy.class)
@JsonInclude(JsonInclude.Include.NON_NULL)
public record Change(ChangeType type, String pairingId, String crewId, String otherCrewId, String otherPairingId,
                     String legId) {

    public static Change swap(String crewId, String pairingId, String otherCrewId, String otherPairingId) {
        return new Change(ChangeType.SWAP, pairingId, crewId, otherCrewId, otherPairingId, null);
    }

    public static Change reserve(String pairingId, String crewId, String reserveCrewId) {
        return new Change(ChangeType.RESERVE, pairingId, crewId, reserveCrewId, null, null);
    }

    public static Change deadhead(String crewId, String legId, String pairingId) {
        return new Change(ChangeType.DEADHEAD, pairingId, crewId, null, null, legId);
    }

    public static Change cancel(String legId, String pairingId) {
        return new Change(ChangeType.CANCEL, pairingId, null, null, null, legId);
    }
}
