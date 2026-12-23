// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

import java.util.List;
import java.util.stream.Stream;

import dev.animesh.crewops.common.events.Change;

/**
 * A validated roster change. Built from the wire form ({@link Change}) so the rest of the service
 * never sees a change with a missing field.
 */
public sealed interface RosterChange {

    String pairingId();

    /** Crews this change names explicitly, in the order they appear. */
    List<String> namedCrews();

    record Swap(String crewId, String pairingId, String otherCrewId, String otherPairingId) implements RosterChange {
        @Override
        public List<String> namedCrews() {
            return List.of(crewId, otherCrewId);
        }
    }

    record Reserve(String pairingId, String crewId, String reserveCrewId) implements RosterChange {
        @Override
        public List<String> namedCrews() {
            return List.of(crewId, reserveCrewId);
        }
    }

    record Deadhead(String crewId, String legId, String pairingId) implements RosterChange {
        @Override
        public List<String> namedCrews() {
            return Stream.ofNullable(crewId).toList();
        }
    }

    record Cancel(String legId, String pairingId) implements RosterChange {
        @Override
        public List<String> namedCrews() {
            return List.of();
        }
    }

    static RosterChange from(Change c) {
        if (c == null || c.type() == null) {
            throw new InvalidChangeException("change type is required");
        }
        return switch (c.type()) {
            case SWAP -> new Swap(req(c.crewId(), "crew_id"), req(c.pairingId(), "pairing_id"),
                    req(c.otherCrewId(), "other_crew_id"), req(c.otherPairingId(), "other_pairing_id"));
            case RESERVE -> new Reserve(req(c.pairingId(), "pairing_id"), req(c.crewId(), "crew_id"),
                    req(c.otherCrewId(), "other_crew_id"));
            case DEADHEAD -> new Deadhead(c.crewId(), req(c.legId(), "leg_id"), req(c.pairingId(), "pairing_id"));
            case CANCEL -> new Cancel(req(c.legId(), "leg_id"), req(c.pairingId(), "pairing_id"));
        };
    }

    private static String req(String value, String field) {
        if (value == null || value.isBlank()) {
            throw new InvalidChangeException(field + " is required for this change type");
        }
        return value;
    }
}
