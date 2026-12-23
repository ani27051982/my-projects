// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;

import net.jqwik.api.Arbitraries;
import net.jqwik.api.Arbitrary;
import net.jqwik.api.Combinators;
import net.jqwik.api.ForAll;
import net.jqwik.api.Property;
import net.jqwik.api.Provide;
import net.jqwik.api.constraints.IntRange;

import dev.animesh.crewops.common.rules.RuleSet;
import dev.animesh.crewops.common.rules.RuleSetParser;

/** Properties of the guard that must hold for any roster, not just the fixtures. */
class LegalityGuardProperties {

    private static final RuleSet RULES = RuleSetParser.bundledDefault();
    private static final LegalityGuard GUARD = new LegalityGuard(RULES);
    private static final OffsetDateTime BASE = OffsetDateTime.of(2026, 3, 1, 0, 0, 0, 0, ZoneOffset.ofHours(-5));

    /** A duty of 1..7 legs starting at a random minute of a given day. */
    private static Arbitrary<DutyPeriod> dutyOnDay(int day) {
        Arbitrary<Integer> startMinute = Arbitraries.integers().between(0, 24 * 60 - 1);
        Arbitrary<List<int[]>> legs = Combinators.combine(
                Arbitraries.integers().between(20, 300), Arbitraries.integers().between(20, 120))
                .as((block, turn) -> new int[]{block, turn}).list().ofMinSize(1).ofMaxSize(7);
        return Combinators.combine(startMinute, legs).as((start, spec) -> {
            OffsetDateTime dep = BASE.plusDays(day).plusMinutes(start);
            List<Leg> out = new ArrayList<>();
            for (int[] s : spec) {
                OffsetDateTime arr = dep.plusMinutes(s[0]);
                out.add(Leg.flown(dep, arr));
                dep = arr.plusMinutes(s[1]);
            }
            return new DutyPeriod("d" + day, out);
        });
    }

    @Provide
    Arbitrary<List<DutyPeriod>> histories() {
        return Arbitraries.integers().between(0, 6).flatMap(n -> {
            List<Arbitrary<DutyPeriod>> days = new ArrayList<>();
            for (int i = 0; i < n; i++) {
                days.add(dutyOnDay(2 * i));
            }
            return Combinators.combine(days).as(list -> list);
        });
    }

    @Provide
    Arbitrary<DutyPeriod> proposed() {
        return dutyOnDay(14);
    }

    @Property(tries = 300)
    void codesAreDistinctSortedAndMatchLegality(@ForAll("histories") List<DutyPeriod> history,
                                                @ForAll("proposed") DutyPeriod proposed) {
        Verdict v = GUARD.check(history, proposed);
        assertThat(v.codes()).isSorted().doesNotHaveDuplicates();
        assertThat(v.legal()).isEqualTo(v.codes().isEmpty());
    }

    @Property(tries = 300)
    void addingHistoryNeverMakesAnIllegalDutyLegal(@ForAll("histories") List<DutyPeriod> history,
                                                   @ForAll("proposed") DutyPeriod proposed) {
        List<String> withHistory = GUARD.check(history, proposed).codes();
        List<String> alone = GUARD.check(List.of(), proposed).codes();
        assertThat(withHistory).containsAll(alone);
    }

    @Property(tries = 300)
    void shiftingEverythingByWholeDaysKeepsTheVerdict(@ForAll("histories") List<DutyPeriod> history,
                                                      @ForAll("proposed") DutyPeriod proposed,
                                                      @ForAll @IntRange(min = 1, max = 400) int days) {
        Verdict original = GUARD.check(history, proposed);
        Verdict shifted = GUARD.check(history.stream().map(d -> shift(d, days)).toList(), shift(proposed, days));
        assertThat(shifted.codes()).isEqualTo(original.codes());
    }

    @Property(tries = 300)
    void anFdpUpToNineHoursNeverBreaksFdpMaxAndOverFourteenAlwaysDoes(@ForAll("proposed") DutyPeriod proposed) {
        Duration fdp = proposed.fdp(RULES);
        List<String> codes = GUARD.check(List.of(), proposed).codes();
        if (fdp.compareTo(Duration.ofHours(9)) <= 0) {
            assertThat(codes).doesNotContain("FDP_MAX");
        }
        if (fdp.compareTo(Duration.ofHours(14)) > 0) {
            assertThat(codes).contains("FDP_MAX");
        }
    }

    @Property(tries = 200)
    void restAtOrAboveTenHoursIsAlwaysLegal(@ForAll @IntRange(min = 0, max = 600) int extraMinutes) {
        DutyPeriod first = new DutyPeriod("a", List.of(Leg.flown(BASE.plusHours(8), BASE.plusHours(10))));
        OffsetDateTime release = first.release(RULES);
        OffsetDateTime dep = release.plusHours(10).plusMinutes(extraMinutes).plusMinutes(RULES.reportBeforeDepartureMinutes());
        DutyPeriod next = new DutyPeriod("b", List.of(Leg.flown(dep, dep.plusHours(1))));
        assertThat(GUARD.check(List.of(first), next).codes()).doesNotContain("MIN_REST");
    }

    private static DutyPeriod shift(DutyPeriod d, int days) {
        return new DutyPeriod(d.id(), d.legs().stream()
                .map(l -> new Leg(l.dep().plusDays(days), l.arr().plusDays(days), l.deadhead())).toList());
    }
}
