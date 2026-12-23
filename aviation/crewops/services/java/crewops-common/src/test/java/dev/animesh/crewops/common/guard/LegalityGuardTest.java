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

    @Test
    void laterDutiesAreOutsideTheCumulativeWindow() {
        // Five heavy duties after the checked one do not count toward its 168 h window.
        List<DutyPeriod> duties = new java.util.ArrayList<>();
        duties.add(duty("FIRST", "2026-03-02T08:00", "2026-03-02T12:00"));
        for (int i = 0; i < 6; i++) {
            String day = "2026-03-0" + (3 + i);
            duties.add(duty("D" + i, day + "T08:00", day + "T12:00", day + "T13:00", day + "T17:30"));
        }
        assertThat(guard.checkAffected(duties, Set.of("FIRST")).legal()).isTrue();
        assertThat(guard.checkAffected(duties, Set.of("D5")).codes()).containsExactly("FDP_168H");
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
