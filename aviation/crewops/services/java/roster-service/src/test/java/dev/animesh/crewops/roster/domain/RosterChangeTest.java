// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.List;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.ChangeType;

class RosterChangeTest {

    @Test
    void mapsEveryWireChangeToItsRecord() {
        assertThat(RosterChange.from(Change.swap("C1", "P1", "C2", "P2")))
                .isEqualTo(new RosterChange.Swap("C1", "P1", "C2", "P2"));
        assertThat(RosterChange.from(Change.reserve("P1", "C1", "R1")))
                .isEqualTo(new RosterChange.Reserve("P1", "C1", "R1"));
        assertThat(RosterChange.from(Change.deadhead(null, "L1", "P1")))
                .isEqualTo(new RosterChange.Deadhead(null, "L1", "P1"));
        assertThat(RosterChange.from(Change.cancel("L1", "P1"))).isEqualTo(new RosterChange.Cancel("L1", "P1"));
    }

    @Test
    void namesTheCrewsItTouches() {
        assertThat(new RosterChange.Swap("C1", "P1", "C2", "P2").namedCrews()).containsExactly("C1", "C2");
        assertThat(new RosterChange.Reserve("P1", "C1", "R1").namedCrews()).containsExactly("C1", "R1");
        assertThat(new RosterChange.Deadhead("C1", "L1", "P1").namedCrews()).containsExactly("C1");
        assertThat(new RosterChange.Deadhead(null, "L1", "P1").namedCrews()).isEmpty();
        assertThat(new RosterChange.Cancel("L1", "P1").namedCrews()).isEmpty();
        assertThat(new RosterChange.Cancel("L1", "P1").pairingId()).isEqualTo("P1");
    }

    @Test
    void rejectsMissingFields() {
        assertThatThrownBy(() -> RosterChange.from(null)).isInstanceOf(InvalidChangeException.class);
        assertThatThrownBy(() -> RosterChange.from(new Change(null, "P", null, null, null, null)))
                .hasMessageContaining("type");
        assertThatThrownBy(() -> RosterChange.from(new Change(ChangeType.SWAP, "P1", "C1", "C2", " ", null)))
                .hasMessageContaining("other_pairing_id");
        assertThatThrownBy(() -> RosterChange.from(new Change(ChangeType.CANCEL, "P1", null, null, null, null)))
                .hasMessageContaining("leg_id");
    }

    @Test
    void applyRequestConvertsItsChanges() {
        var request = new ApplyRequest("o", null, 1L, null, List.of(Change.cancel("L1", "P1")));
        assertThat(request.rosterChanges()).containsExactly(new RosterChange.Cancel("L1", "P1"));
        assertThat(new CrewNotFoundException("X")).hasMessage("unknown crew X");
    }
}
