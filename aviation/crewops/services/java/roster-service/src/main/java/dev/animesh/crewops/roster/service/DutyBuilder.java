// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.guard.DutyPeriod;
import dev.animesh.crewops.common.guard.Leg;
import dev.animesh.crewops.roster.domain.InvalidChangeException;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.repo.RosterRepository.PairingLegRow;

/**
 * Turns pairings into duty periods: a pairing's legs come from pairing_leg -> network.flight_leg,
 * cancelled legs are dropped and deadhead legs are kept as deadheads. A one-day pairing is one duty;
 * a multi-day pairing is split into one duty per stretch of legs, at every gap between two legs of at
 * least {@code crewops.roster.duty-break} (default 8h, below the 10h minimum rest, so a short overnight is
 * still checked as rest rather than counted as duty). Every duty keeps the pairing id. Pending edits (legs
 * to add or cancel) can be overlaid before they are written.
 */
@Component
public class DutyBuilder {

    /** Leg edits not yet written: pairing -> legs added as deadheads, pairing -> legs cancelled. */
    public record Overlay(Map<String, List<String>> addedDeadheads, Map<String, Set<String>> cancelled) {
        public static final Overlay NONE = new Overlay(Map.of(), Map.of());
    }

    static final Duration DEFAULT_DUTY_BREAK = Duration.ofHours(8);

    private final RosterRepository repo;
    private final Duration dutyBreak;

    @Autowired
    public DutyBuilder(RosterRepository repo, @Value("${crewops.roster.duty-break:8h}") Duration dutyBreak) {
        this.repo = repo;
        this.dutyBreak = dutyBreak;
    }

    public DutyBuilder(RosterRepository repo) {
        this(repo, DEFAULT_DUTY_BREAK);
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
                .flatMap(e -> split(e.getKey(), e.getValue()).stream())
                .toList();
    }

    /** One duty per stretch of legs between rest breaks, each carrying the pairing id. */
    List<DutyPeriod> split(String pairingId, List<Leg> legs) {
        List<Leg> sorted = legs.stream().sorted(Comparator.comparing(Leg::dep)).toList();
        List<DutyPeriod> out = new ArrayList<>();
        List<Leg> current = new ArrayList<>();
        for (Leg leg : sorted) {
            if (!current.isEmpty() && Duration.between(current.getLast().arr(), leg.dep()).compareTo(dutyBreak) >= 0) {
                out.add(new DutyPeriod(pairingId, current));
                current = new ArrayList<>();
            }
            current.add(leg);
        }
        out.add(new DutyPeriod(pairingId, current));
        return out;
    }
}
