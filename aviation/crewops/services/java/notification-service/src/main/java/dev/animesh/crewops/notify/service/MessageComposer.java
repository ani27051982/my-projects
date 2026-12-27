// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.RosterChanged;

/** Plain template text, one sentence per change that concerns the crew member. */
@Component
public class MessageComposer {

    public String compose(RosterChanged event, String crewId, Optional<String> briefingId) {
        List<String> lines = new ArrayList<>();
        for (Change c : event.changes()) {
            line(c, crewId, holds(event, c.pairingId(), crewId)).ifPresent(lines::add);
        }
        StringBuilder text = new StringBuilder("Roster v").append(event.rosterVersion()).append(": ");
        if (lines.isEmpty()) {
            text.append("your schedule changed (option ").append(event.optionId()).append(").");
        } else {
            text.append(String.join(" ", lines));
        }
        briefingId.ifPresent(b -> text.append(" Latest ops briefing: ").append(b).append('.'));
        return text.append(" Please acknowledge.").toString();
    }

    /** A cancelled or added leg names no crew: it concerns those who hold its pairing. */
    private static boolean holds(RosterChanged event, String pairingId, String crew) {
        Map<String, List<String>> crews = event.pairingCrews();
        // Events written before the field existed say nothing about it; then every affected crew is told.
        return crews == null || crews.getOrDefault(pairingId, List.of()).contains(crew);
    }

    private static Optional<String> line(Change c, String crew, boolean holdsPairing) {
        return switch (c.type()) {
            case SWAP -> {
                if (crew.equals(c.crewId())) {
                    yield Optional.of("Your pairing %s is now flown by %s; you now fly %s."
                            .formatted(c.pairingId(), c.otherCrewId(), c.otherPairingId()));
                }
                if (crew.equals(c.otherCrewId())) {
                    yield Optional.of("Your pairing %s is now flown by %s; you now fly %s."
                            .formatted(c.otherPairingId(), c.crewId(), c.pairingId()));
                }
                yield Optional.empty();
            }
            case RESERVE -> {
                if (crew.equals(c.crewId())) {
                    yield Optional.of("Your pairing %s is now flown by reserve %s; you are released from it."
                            .formatted(c.pairingId(), c.otherCrewId()));
                }
                if (crew.equals(c.otherCrewId())) {
                    yield Optional.of("You are called from reserve to fly pairing %s in place of %s."
                            .formatted(c.pairingId(), c.crewId()));
                }
                yield Optional.empty();
            }
            case DEADHEAD -> (c.crewId() == null ? holdsPairing : crew.equals(c.crewId()))
                    ? Optional.of("You deadhead on leg %s as part of pairing %s.".formatted(c.legId(), c.pairingId()))
                    : Optional.empty();
            case CANCEL -> holdsPairing
                    ? Optional.of("Leg %s of pairing %s is cancelled.".formatted(c.legId(), c.pairingId()))
                    : Optional.empty();
        };
    }
}
