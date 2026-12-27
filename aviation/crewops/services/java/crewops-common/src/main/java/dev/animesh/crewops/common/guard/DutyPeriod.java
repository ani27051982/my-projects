// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Comparator;
import java.util.List;

import dev.animesh.crewops.common.rules.RuleSet;

/**
 * An ordered list of legs flown in one duty (in roster data, one pairing).
 */
public record DutyPeriod(String id, List<Leg> legs) {

    public DutyPeriod {
        if (legs == null || legs.isEmpty()) {
            throw new IllegalArgumentException("a duty period needs at least one leg");
        }
        legs = legs.stream().sorted(Comparator.comparing(Leg::dep)).toList();
    }

    public OffsetDateTime firstDeparture() {
        return legs.getFirst().dep();
    }

    public OffsetDateTime lastArrival() {
        return legs.getLast().arr();
    }

    /** Report time, kept in the offset of the first departure so its wall clock selects the band. */
    public OffsetDateTime report(RuleSet rules) {
        return firstDeparture().minusMinutes(rules.reportBeforeDepartureMinutes());
    }

    public OffsetDateTime release(RuleSet rules) {
        return lastArrival().plusMinutes(rules.releaseAfterArrivalMinutes());
    }

    /** Flight duty period: report to the last arrival. */
    public Duration fdp(RuleSet rules) {
        return Duration.between(report(rules), lastArrival());
    }

    /** Sum of block time over flown (non-deadhead) legs. */
    public Duration flightTime() {
        return legs.stream().filter(l -> !l.deadhead()).map(Leg::block).reduce(Duration.ZERO, Duration::plus);
    }

    /** The part of the flight duty period that lies inside {@code [from, to]}. */
    public Duration fdpWithin(RuleSet rules, OffsetDateTime from, OffsetDateTime to) {
        return overlap(report(rules), lastArrival(), from, to);
    }

    /** The part of the flight time that lies inside {@code [from, to]}, leg by leg. */
    public Duration flightTimeWithin(OffsetDateTime from, OffsetDateTime to) {
        return legs.stream().filter(l -> !l.deadhead()).map(l -> overlap(l.dep(), l.arr(), from, to))
                .reduce(Duration.ZERO, Duration::plus);
    }

    private static Duration overlap(OffsetDateTime start, OffsetDateTime end, OffsetDateTime from, OffsetDateTime to) {
        OffsetDateTime first = start.isBefore(from) ? from : start;
        OffsetDateTime last = end.isAfter(to) ? to : end;
        return last.isAfter(first) ? Duration.between(first, last) : Duration.ZERO;
    }

    /** Number of flight segments: legs that are not deadheads. */
    public int segments() {
        return (int) legs.stream().filter(l -> !l.deadhead()).count();
    }
}
