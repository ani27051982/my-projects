// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.time.Duration;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.rules.Rule;
import dev.animesh.crewops.common.rules.RuleSet;
import dev.animesh.crewops.common.rules.RuleSetParser;

class LegalityGuardTest {

    private static final RuleSet RULES = RuleSetParser.bundledDefault();
    private final LegalityGuard guard = new LegalityGuard(RULES);

    private static OffsetDateTime t(String local) {
        return OffsetDateTime.parse(local + ":00-05:00");
    }

    private static DutyPeriod duty(String id, String... depArr) {
        List<Leg> legs = new java.util.ArrayList<>();
        for (int i = 0; i < depArr.length; i += 2) {
            legs.add(Leg.flown(t(depArr[i]), t(depArr[i + 1])));
        }
        return new DutyPeriod(id, legs);
    }

    @Test
    void dutyPeriodMeasuresReportReleaseFdpAndFlightTime() {
        DutyPeriod d = duty("P1", "2026-03-02T08:00", "2026-03-02T10:00", "2026-03-02T11:00", "2026-03-02T13:00");
        assertThat(d.report(RULES)).isEqualTo(t("2026-03-02T07:00"));
        assertThat(d.release(RULES)).isEqualTo(t("2026-03-02T13:30"));
        assertThat(d.fdp(RULES)).isEqualTo(Duration.ofHours(6));
        assertThat(d.flightTime()).isEqualTo(Duration.ofHours(4));
        assertThat(d.segments()).isEqualTo(2);
        assertThat(guard.rules()).isSameAs(RULES);
    }

    @Test
    void deadheadCountsInFdpButNotAsSegmentOrFlightTime() {
        DutyPeriod d = new DutyPeriod("P1", List.of(
                new Leg(t("2026-03-02T08:00"), t("2026-03-02T10:00"), true),
                Leg.flown(t("2026-03-02T11:00"), t("2026-03-02T13:00"))));
        assertThat(d.segments()).isEqualTo(1);
        assertThat(d.flightTime()).isEqualTo(Duration.ofHours(2));
        assertThat(d.fdp(RULES)).isEqualTo(Duration.ofHours(6));
    }

    @Test
    void legsAreSortedByDeparture() {
        DutyPeriod d = duty("P1", "2026-03-02T11:00", "2026-03-02T13:00", "2026-03-02T08:00", "2026-03-02T10:00");
        assertThat(d.firstDeparture()).isEqualTo(t("2026-03-02T08:00"));
        assertThat(d.lastArrival()).isEqualTo(t("2026-03-02T13:00"));
    }

    @Test
    void rejectsEmptyDutyAndBackwardsLeg() {
        assertThatThrownBy(() -> new DutyPeriod("x", List.of())).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> new DutyPeriod("x", null)).isInstanceOf(IllegalArgumentException.class);
        assertThatThrownBy(() -> Leg.flown(t("2026-03-02T10:00"), t("2026-03-02T09:00")))
                .isInstanceOf(IllegalArgumentException.class);
    }

    @Test
    void rosterFormChecksAffectedDutiesOnly() {
        DutyPeriod tooLong = duty("OLD", "2026-03-01T08:00", "2026-03-01T12:00", "2026-03-01T13:00", "2026-03-01T22:00");
        DutyPeriod fine = duty("NEW", "2026-03-03T08:00", "2026-03-03T10:00");

        assertThat(guard.checkAffected(List.of(tooLong, fine), Set.of("NEW")).legal()).isTrue();
        Verdict both = guard.checkAffected(List.of(tooLong, fine), Set.of("NEW", "OLD"));
        assertThat(both.codes()).contains("FDP_MAX", "FLIGHT_TIME_MAX");
        assertThat(both.violations()).allMatch(v -> v.dutyId().equals("OLD"));
    }

    @Test
    void rosterFormChecksRestBeforeTheDutyAfterAnAffectedOne() {
        DutyPeriod moved = duty("MOVED", "2026-03-02T14:00", "2026-03-02T20:00");
        DutyPeriod next = duty("NEXT", "2026-03-03T06:00", "2026-03-03T08:00");

        Verdict verdict = guard.checkAffected(List.of(next, moved), Set.of("MOVED"));

        assertThat(verdict.codes()).containsExactly("MIN_REST");
        assertThat(verdict.violations().getFirst().dutyId()).isEqualTo("NEXT");
        assertThat(verdict.violations().getFirst().detail()).contains("8.50");
    }

    @Test
    void rosterFormDoesNotDoubleCheckRestWhenNextDutyIsAlsoAffected() {
        DutyPeriod a = duty("A", "2026-03-02T14:00", "2026-03-02T20:00");
        DutyPeriod b = duty("B", "2026-03-03T06:00", "2026-03-03T08:00");

        Verdict verdict = guard.checkAffected(List.of(a, b), Set.of("A", "B"));

        assertThat(verdict.violations()).hasSize(1);
        assertThat(guard.checkAffected(List.of(a, b), Set.of()).legal()).isTrue();
    }

    /** A day of 10.5 h flight duty and 8.5 h flight time. */
    private static DutyPeriod heavy(String id, String day) {
        return duty(id, day + "T08:00", day + "T12:00", day + "T13:00", day + "T17:30");
    }

    @Test
    void anAddedDutyCountsInTheWindowsOfTheDutiesAfterIt() {
        // Five days of 10.5 h are legal; a sixth duty before them puts the last day over 60 h in 168 h.
        List<DutyPeriod> later = List.of(heavy("D0", "2026-03-04"), heavy("D1", "2026-03-05"),
                heavy("D2", "2026-03-06"), heavy("D3", "2026-03-07"), heavy("D4", "2026-03-08"));
        assertThat(guard.checkAffected(later, Set.of("D0", "D1", "D2", "D3", "D4")).legal()).isTrue();

        List<DutyPeriod> duties = new java.util.ArrayList<>(later);
        duties.add(heavy("ADDED", "2026-03-03"));
        Verdict verdict = guard.checkAffected(duties, Set.of("ADDED"));
        assertThat(verdict.codes()).containsExactly("FDP_168H");
        assertThat(verdict.violations()).singleElement()
                .satisfies(v -> assertThat(v.dutyId()).isEqualTo("D4"))
                .satisfies(v -> assertThat(v.detail()).contains("63.00 h in 168.00 h"));
    }

    @Test
    void anOldBreachThatTheChangeHasNoPartInDoesNotBlockIt() {
        // Six heavy days are over 60 h on the last one, but the changed duty lies outside every window of theirs.
        List<DutyPeriod> duties = new java.util.ArrayList<>();
        for (int i = 0; i < 6; i++) {
            duties.add(heavy("OLD" + i, "2026-03-1" + i));
        }
        assertThat(guard.checkAffected(duties, Set.of("OLD5")).codes()).containsExactly("FDP_168H");
        duties.add(duty("CHANGED", "2026-03-02T08:00", "2026-03-02T10:00"));
        assertThat(guard.checkAffected(duties, Set.of("CHANGED")).legal()).isTrue();
    }

    @Test
    void onlyThePartOfADutyInsideTheWindowCounts() {
        // Four days of 10.5 h and a proposed one leave 7.5 h; the window opens at 17:30 on 2 March.
        List<DutyPeriod> four = List.of(heavy("a", "2026-03-04"), heavy("b", "2026-03-05"),
                heavy("c", "2026-03-06"), heavy("d", "2026-03-07"));
        DutyPeriod proposed = heavy("p", "2026-03-09");
        List<DutyPeriod> history = new java.util.ArrayList<>(four);
        history.add(duty("exactly", "2026-03-02T15:00", "2026-03-02T19:00", "2026-03-02T20:00", "2026-03-03T01:00"));
        assertThat(guard.check(history, proposed).legal()).as("7.5 h inside of 11 h: exactly 60 h").isTrue();

        history.set(4, duty("over", "2026-03-02T15:00", "2026-03-02T19:00", "2026-03-02T20:00", "2026-03-03T01:01"));
        assertThat(guard.check(history, proposed).codes()).containsExactly("FDP_168H");
    }

    @Test
    void flightTimeInTheWindowIsCountedLegByLeg() {
        // Eleven days of 8.5 h are 93.5 h. The window opens at 17:30 on 2 March, inside the first duty's second leg.
        DutyPeriod proposed = heavy("p", "2026-03-30");
        List<DutyPeriod> history = new java.util.ArrayList<>();
        for (int day = 5; day <= 23; day += 2) {
            history.add(heavy("d" + day, "2026-03-%02d".formatted(day)));
        }
        history.add(duty("partly", "2026-03-02T12:00", "2026-03-02T15:00", "2026-03-02T16:00", "2026-03-03T00:00"));
        assertThat(guard.check(history, proposed).legal()).as("6.5 h of the 11 h inside: exactly 100 h").isTrue();
        history.set(10, duty("partly", "2026-03-02T12:00", "2026-03-02T15:00", "2026-03-02T16:00", "2026-03-03T00:01"));
        assertThat(guard.check(history, proposed).codes()).containsExactly("FLIGHT_TIME_672H");
    }

    @Test
    void verdictCodesAreDistinctAndSorted() {
        Verdict v = new Verdict(List.of(new Violation("MIN_REST", "a", ""), new Violation("FDP_MAX", "b", ""),
                new Violation("MIN_REST", "c", "")));
        assertThat(v.codes()).containsExactly("FDP_MAX", "MIN_REST");
        assertThat(v.legal()).isFalse();
        assertThat(Verdict.LEGAL.legal()).isTrue();
    }

    @Test
    void missingBandIsAnError() {
        RuleSet gap = new RuleSet("gap", 1, 60, 30, List.of(
                new Rule.FdpMaxTable("FDP_MAX", List.of(new Rule.FdpBand(LocalTime.of(0, 0), LocalTime.of(1, 0), List.of(9.0))))));
        LegalityGuard g = new LegalityGuard(gap);
        DutyPeriod d = duty("P", "2026-03-02T08:00", "2026-03-02T10:00");
        assertThatThrownBy(() -> g.check(List.of(), d)).isInstanceOf(IllegalStateException.class);

        RuleSet ftGap = new RuleSet("gap", 1, 60, 30, List.of(new Rule.FlightTimeMaxTable("FLIGHT_TIME_MAX",
                List.of(new Rule.FlightTimeBand(LocalTime.of(0, 0), LocalTime.of(1, 0), 8)))));
        assertThatThrownBy(() -> new LegalityGuard(ftGap).check(List.of(), d)).isInstanceOf(IllegalStateException.class);
    }

    @Test
    void segmentsAboveTheTableUseTheLastColumn() {
        Rule.FdpBand band = new Rule.FdpBand(LocalTime.of(7, 0), LocalTime.of(11, 59), List.of(14.0, 13.0));
        assertThat(band.limitFor(0)).isEqualTo(14.0);
        assertThat(band.limitFor(9)).isEqualTo(13.0);
        assertThat(band.contains(LocalTime.of(11, 59))).isTrue();
        assertThat(band.contains(LocalTime.of(12, 0))).isFalse();
    }

    @Test
    void asDurationRoundsToSeconds() {
        assertThat(LegalityGuard.asDuration(11.5)).isEqualTo(Duration.ofMinutes(690));
    }
}
