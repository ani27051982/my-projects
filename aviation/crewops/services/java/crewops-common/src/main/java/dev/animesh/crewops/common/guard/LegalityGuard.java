// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import java.time.Duration;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.function.BiFunction;
import java.util.stream.IntStream;

import dev.animesh.crewops.common.rules.Rule;
import dev.animesh.crewops.common.rules.RuleSet;

/**
 * Checks duty periods against a rule set. The Python rule checker implements the same semantics and
 * both run the shared fixtures in {@code rules/fixtures}.
 *
 * <p>A value exactly at a limit is legal. Cumulative windows end at the last arrival of the duty
 * being checked and count the part of every duty that lies inside {@code [end - window, end]}: flight
 * duty from report to last arrival, flight time leg by leg.
 */
public final class LegalityGuard {

    private final RuleSet rules;

    public LegalityGuard(RuleSet rules) {
        this.rules = rules;
    }

    public RuleSet rules() {
        return rules;
    }

    /**
     * Fixture form: per-duty rules and rest are checked for {@code proposed} only; cumulative rules
     * use every duty in {@code history} plus {@code proposed}.
     */
    public Verdict check(List<DutyPeriod> history, DutyPeriod proposed) {
        List<DutyPeriod> all = new ArrayList<>(history);
        all.add(proposed);
        List<DutyPeriod> sorted = sort(all);
        int index = indexOfIdentity(sorted, proposed);
        List<Violation> out = new ArrayList<>();
        evaluate(sorted, index, out);
        return new Verdict(out);
    }

    /**
     * Roster form: every duty whose id is in {@code affectedIds} is checked, and so is what a changed
     * duty does to the unchanged ones after it: the rest before the next duty, and the cumulative
     * limits of every later duty whose window an affected duty reaches into. A breach that no
     * affected duty has a part in is not reported, so an old problem elsewhere does not block a change.
     */
    public Verdict checkAffected(List<DutyPeriod> duties, Set<String> affectedIds) {
        List<DutyPeriod> sorted = sort(duties);
        List<DutyPeriod> affected = sorted.stream().filter(d -> affectedIds.contains(d.id())).toList();
        if (affected.isEmpty()) {
            return Verdict.LEGAL;
        }
        List<Violation> out = new ArrayList<>();
        for (int i = 0; i < sorted.size(); i++) {
            DutyPeriod duty = sorted.get(i);
            if (affectedIds.contains(duty.id())) {
                evaluate(sorted, i, out);
            } else {
                if (i > 0 && affectedIds.contains(sorted.get(i - 1).id())) {
                    checkRest(sorted, i, out);
                }
                checkCumulative(sorted, duty, affected, out);
            }
        }
        return new Verdict(out.stream().distinct().toList());
    }

    private void evaluate(List<DutyPeriod> sorted, int index, List<Violation> out) {
        DutyPeriod duty = sorted.get(index);
        for (Rule rule : rules.rules()) {
            switch (rule) {
                case Rule.FdpMaxTable t -> {
                    LocalTime local = reportLocal(duty);
                    double limit = t.bands().stream().filter(b -> b.contains(local)).findFirst()
                            .map(b -> b.limitFor(duty.segments()))
                            .orElseThrow(() -> new IllegalStateException("no FDP band for " + local));
                    Duration fdp = duty.fdp(rules);
                    if (exceeds(fdp, limit)) {
                        out.add(new Violation(t.code(), duty.id(),
                                "FDP %s h over %s h (report %s, %d segments)".formatted(
                                        hours(fdp), fmt(limit), local, duty.segments())));
                    }
                }
                case Rule.FlightTimeMaxTable t -> {
                    LocalTime local = reportLocal(duty);
                    double limit = t.bands().stream().filter(b -> b.contains(local)).findFirst()
                            .map(Rule.FlightTimeBand::hours)
                            .orElseThrow(() -> new IllegalStateException("no flight-time band for " + local));
                    Duration flown = duty.flightTime();
                    if (exceeds(flown, limit)) {
                        out.add(new Violation(t.code(), duty.id(),
                                "flight time %s h over %s h".formatted(hours(flown), fmt(limit))));
                    }
                }
                case Rule.MinRest r -> checkRest(sorted, index, r, out);
                case Rule.CumulativeFdp c -> cumulative(sorted, duty, List.of(), c, out);
                case Rule.CumulativeFlightTime c -> cumulative(sorted, duty, List.of(), c, out);
            }
        }
    }

    private void checkCumulative(List<DutyPeriod> sorted, DutyPeriod duty, List<DutyPeriod> affected,
                                 List<Violation> out) {
        for (Rule rule : rules.rules()) {
            if (rule instanceof Rule.CumulativeFdp c) {
                cumulative(sorted, duty, affected, c, out);
            } else if (rule instanceof Rule.CumulativeFlightTime c) {
                cumulative(sorted, duty, affected, c, out);
            }
        }
    }

    private void checkRest(List<DutyPeriod> sorted, int index, List<Violation> out) {
        for (Rule rule : rules.rules()) {
            if (rule instanceof Rule.MinRest r) {
                checkRest(sorted, index, r, out);
            }
        }
    }

    private void checkRest(List<DutyPeriod> sorted, int index, Rule.MinRest r, List<Violation> out) {
        if (index == 0) {
            return;
        }
        DutyPeriod previous = sorted.get(index - 1);
        DutyPeriod duty = sorted.get(index);
        Duration rest = Duration.between(previous.release(rules), duty.report(rules));
        if (rest.compareTo(asDuration(r.hours())) < 0) {
            out.add(new Violation(r.code(), duty.id(),
                    "rest %s h before report, minimum %s h".formatted(hours(rest), fmt(r.hours()))));
        }
    }

    private void cumulative(List<DutyPeriod> sorted, DutyPeriod duty, List<DutyPeriod> affected,
                            Rule.CumulativeFdp c, List<Violation> out) {
        cumulative(sorted, duty, affected, c.code(), c.windowHours(), c.maxHours(),
                (d, start) -> d.fdpWithin(rules, start, duty.lastArrival()), "FDP", out);
    }

    private void cumulative(List<DutyPeriod> sorted, DutyPeriod duty, List<DutyPeriod> affected,
                            Rule.CumulativeFlightTime c, List<Violation> out) {
        cumulative(sorted, duty, affected, c.code(), c.windowHours(), c.maxHours(),
                (d, start) -> d.flightTimeWithin(start, duty.lastArrival()), "flight time", out);
    }

    /** Reports a total over the limit; with a list of affected duties only when at least one of them counts in it. */
    private static void cumulative(List<DutyPeriod> sorted, DutyPeriod duty, List<DutyPeriod> affected, String code,
                                   double windowHours, double maxHours,
                                   BiFunction<DutyPeriod, OffsetDateTime, Duration> inWindow, String what,
                                   List<Violation> out) {
        OffsetDateTime start = duty.lastArrival().minus(asDuration(windowHours));
        Duration total = sorted.stream().map(d -> inWindow.apply(d, start)).reduce(Duration.ZERO, Duration::plus);
        boolean involved = affected.isEmpty() || affected.stream().anyMatch(d -> inWindow.apply(d, start).isPositive());
        if (exceeds(total, maxHours) && involved) {
            out.add(new Violation(code, duty.id(), "%s %s h in %s h, maximum %s h".formatted(
                    what, hours(total), fmt(windowHours), fmt(maxHours))));
        }
    }

    private LocalTime reportLocal(DutyPeriod duty) {
        return duty.report(rules).toLocalTime().truncatedTo(ChronoUnit.MINUTES);
    }

    private List<DutyPeriod> sort(List<DutyPeriod> duties) {
        return duties.stream().sorted(Comparator.comparing((DutyPeriod d) -> d.report(rules))).toList();
    }

    /** Position of {@code target} itself (not an equal duty); sorting keeps every reference, so it is always found. */
    private static int indexOfIdentity(List<DutyPeriod> list, DutyPeriod target) {
        return IntStream.range(0, list.size()).filter(i -> list.get(i) == target).findFirst().orElseThrow();
    }

    private static boolean exceeds(Duration value, double limitHours) {
        return value.compareTo(asDuration(limitHours)) > 0;
    }

    static Duration asDuration(double hours) {
        return Duration.ofSeconds(Math.round(hours * 3600));
    }

    private static String hours(Duration d) {
        return fmt(d.toSeconds() / 3600.0);
    }

    private static String fmt(double v) {
        return String.format(Locale.ROOT, "%.2f", v);
    }
}
