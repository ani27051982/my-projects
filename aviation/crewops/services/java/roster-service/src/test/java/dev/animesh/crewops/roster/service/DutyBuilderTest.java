// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.guard.DutyPeriod;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.repo.RosterRepository.PairingLegRow;

class DutyBuilderTest {

    private static final OffsetDateTime DAY1 = OffsetDateTime.parse("2026-06-01T08:00:00-05:00");

    private static PairingLegRow row(String pairing, int seq, OffsetDateTime dep, int blockMinutes, boolean cancelled) {
        return new PairingLegRow(pairing, seq, pairing + "-L" + seq, false, cancelled, dep, dep.plusMinutes(blockMinutes));
    }

    @Test
    void aMultiDayPairingIsOneDutyPerDayWithThePairingId() {
        RosterRepository repo = mock(RosterRepository.class);
        when(repo.pairingLegs(List.of("P1"))).thenReturn(List.of(
                row("P1", 1, DAY1, 120, false),
                row("P1", 2, DAY1.plusHours(3), 90, false),
                // 13 h overnight, then the next day's legs, one of them cancelled
                row("P1", 3, DAY1.plusHours(17).plusMinutes(30), 120, false),
                row("P1", 4, DAY1.plusHours(20), 60, true),
                row("P1", 5, DAY1.plusHours(21), 60, false)));

        List<DutyPeriod> duties = new DutyBuilder(repo).duties(List.of("P1"), DutyBuilder.Overlay.NONE);

        assertThat(duties).extracting(DutyPeriod::id).containsExactly("P1", "P1");
        assertThat(duties.get(0).legs()).hasSize(2);
        assertThat(duties.get(1).legs()).hasSize(2);
        assertThat(duties.get(1).firstDeparture()).isEqualTo(DAY1.plusHours(17).plusMinutes(30));
    }

    @Test
    void shortGapsStayInOneDutyAndTheBreakIsConfigurable() {
        RosterRepository repo = mock(RosterRepository.class);
        when(repo.pairingLegs(List.of("P2"))).thenReturn(List.of(
                row("P2", 1, DAY1, 60, false),
                row("P2", 2, DAY1.plusHours(6), 60, false)));

        assertThat(new DutyBuilder(repo).duties(List.of("P2"), DutyBuilder.Overlay.NONE)).hasSize(1);
        assertThat(new DutyBuilder(repo, Duration.ofHours(4)).duties(List.of("P2"), DutyBuilder.Overlay.NONE))
                .hasSize(2);
    }

    @Test
    void overlaysAddDeadheadsAndCancelLegsBeforeSplitting() {
        RosterRepository repo = mock(RosterRepository.class);
        when(repo.pairingLegs(List.of("P3"))).thenReturn(List.of(row("P3", 1, DAY1, 60, false),
                row("P3", 2, DAY1.plusHours(2), 60, false)));
        when(repo.leg("X1")).thenReturn(java.util.Optional.of(
                new RosterRepository.LegRow("X1", DAY1.minusHours(2), DAY1.minusHours(1))));
        var overlay = new DutyBuilder.Overlay(Map.of("P3", List.of("X1")), Map.of("P3", Set.of("P3-L2")));

        List<DutyPeriod> duties = new DutyBuilder(repo).duties(List.of("P3"), overlay);

        assertThat(duties).hasSize(1);
        assertThat(duties.getFirst().legs()).extracting(l -> l.deadhead()).containsExactly(true, false);
    }
}
