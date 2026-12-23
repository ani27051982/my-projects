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
import java.util.TreeSet;
import java.util.function.Function;
import java.util.stream.IntStream;

import dev.animesh.crewops.common.rules.Rule;
import dev.animesh.crewops.common.rules.RuleSet;

/**
 * Checks duty periods against a rule set. The Python rule checker implements the same semantics and
 * both run the shared fixtures in {@code rules/fixtures}.
 *
 * <p>A value exactly at a limit is legal. Cumulative windows end at the last arrival of the duty
 * being checked and count every duty whose report falls inside {@code [end - window, end]}.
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
     * Roster form: every duty whose id is in {@code affectedIds} is checked, and so is the rest
     * before the duty that follows each affected one (moving a duty can shorten that rest).
     */
    public Verdict checkAffected(List<DutyPeriod> duties, Set<String> affectedIds) {
        List<DutyPeriod> sorted = sort(duties);
        List<Violation> out = new ArrayList<>();
        Set<Integer> restChecked = new TreeSet<>();
        for (int i = 0; i < sorted.size(); i++) {
            if (affectedIds.contains(sorted.get(i).id())) {
                evaluate(sorted, i, out);
                restChecked.add(i);
            }
        }
        for (int i = 0; i < sorted.size(); i++) {
            if (affectedIds.contains(sorted.get(i).id()) && i + 1 < sorted.size() && !restChecked.contains(i + 1)) {
                checkRest(sorted, i + 1, out);
                restChecked.add(i + 1);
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
                case Rule.CumulativeFdp c -> cumulative(sorted, duty, c.code(), c.windowHours(), c.maxHours(),
                        d -> d.fdp(rules), "FDP", out);
                case Rule.CumulativeFlightTime c -> cumulative(sorted, duty, c.code(), c.windowHours(), c.maxHours(),
                        DutyPeriod::flightTime, "flight time", out);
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

    private void cumulative(List<DutyPeriod> sorted, DutyPeriod duty, String code, double windowHours,
                            double maxHours, Function<DutyPeriod, Duration> measure, String what,
                            List<Violation> out) {
        OffsetDateTime end = duty.lastArrival();
        OffsetDateTime start = end.minus(asDuration(windowHours));
        Duration total = sorted.stream()
                .filter(d -> {
                    OffsetDateTime report = d.report(rules);
                    return !report.isBefore(start) && !report.isAfter(end);
                })
                .map(measure)
                .reduce(Duration.ZERO, Duration::plus);
        if (exceeds(total, maxHours)) {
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
