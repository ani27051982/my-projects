// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.guard.DutyPeriod;
import dev.animesh.crewops.common.guard.LegalityGuard;
import dev.animesh.crewops.common.guard.Verdict;
import dev.animesh.crewops.roster.domain.CrewViolation;
import dev.animesh.crewops.roster.domain.InvalidChangeException;
import dev.animesh.crewops.roster.domain.RosterChange;
import dev.animesh.crewops.roster.repo.RosterRepository;

/**
 * Applies changes to an in-memory copy of the affected part of the roster and runs the guard for
 * every crew whose duties changed. Nothing is written here.
 */
@Component
public class RosterPlanner {

    /**
     * Days loaded on each side of a changed pairing: the 672 h window plus a margin. Before it for its own
     * totals, after it because it counts in the totals of the duties that follow.
     */
    static final int WINDOW_DAYS = 29;

    /**
     * The planned roster.
     *
     * @param before     crew -> pairings held before the change (only crews the change touched)
     * @param after      crew -> pairings held after the change
     * @param overlay    leg edits to write
     * @param crewIds    every crew the change touched, in order of first mention
     * @param violations guard violations; empty when the plan is legal
     */
    public record Plan(Map<String, Set<String>> before, Map<String, Set<String>> after, DutyBuilder.Overlay overlay,
                       List<String> crewIds, List<CrewViolation> violations) {

        public boolean legal() {
            return violations.isEmpty();
        }
    }

    private final RosterRepository repo;
    private final DutyBuilder dutyBuilder;
    private final RuleSetProvider rules;

    public RosterPlanner(RosterRepository repo, DutyBuilder dutyBuilder, RuleSetProvider rules) {
        this.repo = repo;
        this.dutyBuilder = dutyBuilder;
        this.rules = rules;
    }

    public Plan plan(List<RosterChange> changes) {
        State st = new State();
        for (RosterChange change : changes) {
            switch (change) {
                case RosterChange.Swap s -> {
                    if (s.crewId().equals(s.otherCrewId())) {
                        throw new InvalidChangeException("a swap needs two different crews");
                    }
                    st.requireHolds(s.crewId(), s.pairingId());
                    st.requireHolds(s.otherCrewId(), s.otherPairingId());
                    st.move(s.crewId(), s.pairingId(), s.otherCrewId());
                    st.move(s.otherCrewId(), s.otherPairingId(), s.crewId());
                }
                case RosterChange.Reserve r -> {
                    st.requireCrew(r.reserveCrewId());
                    st.requireHolds(r.crewId(), r.pairingId());
                    if (st.holdings(r.reserveCrewId()).contains(r.pairingId())) {
                        throw new InvalidChangeException(r.reserveCrewId() + " already holds " + r.pairingId());
                    }
                    st.move(r.crewId(), r.pairingId(), r.reserveCrewId());
                }
                case RosterChange.Deadhead d -> {
                    if (!repo.pairingExists(d.pairingId())) {
                        throw new InvalidChangeException("unknown pairing " + d.pairingId());
                    }
                    if (repo.leg(d.legId()).isEmpty()) {
                        throw new InvalidChangeException("unknown leg " + d.legId());
                    }
                    if (d.crewId() != null) {
                        st.requireHolds(d.crewId(), d.pairingId());
                    }
                    st.added.computeIfAbsent(d.pairingId(), k -> new ArrayList<>()).add(d.legId());
                    st.touchPairing(d.pairingId(), d.namedCrews());
                }
                case RosterChange.Cancel c -> {
                    boolean live = repo.pairingLegs(List.of(c.pairingId())).stream()
                            .anyMatch(l -> l.legId().equals(c.legId()) && !l.cancelled());
                    if (!live) {
                        throw new InvalidChangeException("leg " + c.legId() + " is not a live leg of " + c.pairingId());
                    }
                    st.cancelled.computeIfAbsent(c.pairingId(), k -> new HashSet<>()).add(c.legId());
                    st.touchPairing(c.pairingId(), List.of());
                }
            }
        }
        DutyBuilder.Overlay overlay = new DutyBuilder.Overlay(Map.copyOf(st.added), Map.copyOf(st.cancelled));
        List<CrewViolation> violations = new ArrayList<>();
        LegalityGuard guard = rules.guard();
        for (String crew : st.order) {
            Set<String> affected = st.affected.getOrDefault(crew, Set.of());
            if (affected.isEmpty()) {
                continue;
            }
            List<DutyPeriod> duties = dutyBuilder.duties(window(st.holdings(crew), affected), overlay);
            Verdict verdict = guard.checkAffected(duties, affected);
            verdict.violations().forEach(v -> violations.add(
                    new CrewViolation(crew, v.code(), "pairing " + v.dutyId() + ": " + v.detail())));
        }
        return new Plan(st.before, st.after, overlay, List.copyOf(st.order), violations);
    }

    /** Pairings of the crew whose service date is near any affected pairing. */
    private Collection<String> window(Set<String> holdings, Set<String> affected) {
        Map<String, LocalDate> dates = repo.serviceDates(holdings);
        LocalDate first = affected.stream().map(dates::get).min(LocalDate::compareTo).orElseThrow();
        LocalDate last = affected.stream().map(dates::get).max(LocalDate::compareTo).orElseThrow();
        LocalDate from = first.minusDays(WINDOW_DAYS);
        LocalDate to = last.plusDays(WINDOW_DAYS);
        return holdings.stream().filter(p -> {
            LocalDate d = dates.get(p);
            return !d.isBefore(from) && !d.isAfter(to);
        }).sorted().toList();
    }

    /** Working copy of the touched part of the roster. */
    private final class State {
        final Map<String, Set<String>> before = new LinkedHashMap<>();
        final Map<String, Set<String>> after = new LinkedHashMap<>();
        final Map<String, Set<String>> affected = new HashMap<>();
        final Map<String, List<String>> added = new LinkedHashMap<>();
        final Map<String, Set<String>> cancelled = new LinkedHashMap<>();
        final Set<String> order = new LinkedHashSet<>();

        Set<String> holdings(String crew) {
            if (!after.containsKey(crew)) {
                Set<String> current = repo.currentPairings(List.of(crew)).get(crew);
                before.put(crew, Set.copyOf(current));
                after.put(crew, new HashSet<>(current));
            }
            return after.get(crew);
        }

        void requireCrew(String crew) {
            if (!repo.crewExists(crew)) {
                throw new InvalidChangeException("unknown crew " + crew);
            }
        }

        void requireHolds(String crew, String pairing) {
            requireCrew(crew);
            if (!holdings(crew).contains(pairing)) {
                throw new InvalidChangeException(crew + " does not hold pairing " + pairing);
            }
        }

        void move(String from, String pairing, String to) {
            holdings(from).remove(pairing);
            holdings(to).add(pairing);
            order.add(from);
            order.add(to);
            affected.computeIfAbsent(to, k -> new HashSet<>()).add(pairing);
        }

        /** Every crew holding the pairing after the earlier changes is affected by a leg edit. */
        void touchPairing(String pairing, List<String> named) {
            order.addAll(named);
            Set<String> candidates = new LinkedHashSet<>(repo.crewsOnPairing(pairing));
            candidates.addAll(after.keySet());
            for (String crew : candidates) {
                if (holdings(crew).contains(pairing)) {
                    order.add(crew);
                    affected.computeIfAbsent(crew, k -> new HashSet<>()).add(pairing);
                }
            }
        }
    }
}
