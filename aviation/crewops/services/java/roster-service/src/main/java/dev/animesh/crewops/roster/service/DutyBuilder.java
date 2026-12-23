// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.guard.DutyPeriod;
import dev.animesh.crewops.common.guard.Leg;
import dev.animesh.crewops.roster.domain.InvalidChangeException;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.repo.RosterRepository.PairingLegRow;

/**
 * Turns pairings into duty periods: one pairing is one duty, its legs come from
 * pairing_leg -> network.flight_leg, cancelled legs are dropped and deadhead legs are kept as
 * deadheads. Pending edits (legs to add or cancel) can be overlaid before they are written.
 */
@Component
public class DutyBuilder {

    /** Leg edits not yet written: pairing -> legs added as deadheads, pairing -> legs cancelled. */
    public record Overlay(Map<String, List<String>> addedDeadheads, Map<String, Set<String>> cancelled) {
        public static final Overlay NONE = new Overlay(Map.of(), Map.of());
    }

    private final RosterRepository repo;

    public DutyBuilder(RosterRepository repo) {
        this.repo = repo;
    }

    public List<DutyPeriod> duties(Collection<String> pairingIds, Overlay overlay) {
        Map<String, List<Leg>> legs = new LinkedHashMap<>();
        pairingIds.forEach(p -> legs.put(p, new ArrayList<>()));
        for (PairingLegRow row : repo.pairingLegs(pairingIds)) {
            boolean cancelled = row.cancelled()
                    || overlay.cancelled().getOrDefault(row.pairingId(), Set.of()).contains(row.legId());
            if (!cancelled) {
                legs.get(row.pairingId()).add(new Leg(row.dep(), row.arr(), row.deadhead()));
            }
        }
        overlay.addedDeadheads().forEach((pairing, added) -> {
            if (legs.containsKey(pairing)) {
                for (String legId : added) {
                    var leg = repo.leg(legId).orElseThrow(() -> new InvalidChangeException("unknown leg " + legId));
                    legs.get(pairing).add(new Leg(leg.dep(), leg.arr(), true));
                }
            }
        });
        return legs.entrySet().stream()
                .filter(e -> !e.getValue().isEmpty())
                .map(e -> new DutyPeriod(e.getKey(), e.getValue()))
                .toList();
    }
}
