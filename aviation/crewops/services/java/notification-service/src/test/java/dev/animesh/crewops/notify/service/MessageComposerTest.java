// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.RosterChanged;

class MessageComposerTest {

    private final MessageComposer composer = new MessageComposer();

    private String text(String crew, Change... changes) {
        return composer.compose(new RosterChanged("e", Instant.now(), "opt-9", "sc", 120, List.of(crew),
                List.of(changes), null, null), crew, Optional.empty());
    }

    @Test
    void swapIsDescribedFromBothSides() {
        Change swap = Change.swap("C-1", "P-1", "C-2", "P-2");
        assertThat(text("C-1", swap)).isEqualTo("Roster v120: Your pairing P-1 is now flown by C-2; you now fly P-2. Please acknowledge.");
        assertThat(text("C-2", swap)).contains("Your pairing P-2 is now flown by C-1; you now fly P-1.");
        assertThat(text("C-3", swap)).contains("your schedule changed (option opt-9)");
    }

    @Test
    void reserveDeadheadAndCancel() {
        Change reserve = Change.reserve("P-0412", "C-041", "R-007");
        assertThat(text("C-041", reserve)).contains("Your pairing P-0412 is now flown by reserve R-007");
        assertThat(text("R-007", reserve)).contains("You are called from reserve to fly pairing P-0412 in place of C-041.");
        assertThat(text("X", reserve)).contains("your schedule changed");
        assertThat(text("C-1", Change.deadhead("C-1", "L5", "P-1"))).contains("You deadhead on leg L5 as part of pairing P-1.");
        assertThat(text("C-2", Change.deadhead("C-1", "L5", "P-1"))).contains("your schedule changed");
        assertThat(text("C-2", Change.deadhead(null, "L5", "P-1"))).contains("You deadhead on leg L5");
        assertThat(text("C-2", Change.cancel("L3", "P-1"))).contains("Leg L3 of pairing P-1 is cancelled.");
    }

    /** One plan often changes several pairings; a crew reads only about its own. */
    @Test
    void aCancelledLegIsToldOnlyToTheCrewsOfThatPairing() {
        RosterChanged event = new RosterChanged("e", Instant.now(), "opt-9", "sc", 120, List.of("C-1", "C-2"),
                List.of(Change.cancel("L1", "P-1"), Change.cancel("L3", "P-2"), Change.deadhead(null, "L5", "P-2")),
                Map.of("P-1", List.of("C-1"), "P-2", List.of("C-2")), null);
        assertThat(composer.compose(event, "C-1", Optional.empty()))
                .isEqualTo("Roster v120: Leg L1 of pairing P-1 is cancelled. Please acknowledge.");
        assertThat(composer.compose(event, "C-2", Optional.empty())).isEqualTo("Roster v120: Leg L3 of pairing P-2 "
                + "is cancelled. You deadhead on leg L5 as part of pairing P-2. Please acknowledge.");
    }

    @Test
    void mentionsTheLatestBriefing() {
        String t = composer.compose(new RosterChanged("e", Instant.now(), "o", null, 5, List.of("C"),
                List.of(Change.cancel("L", "P")), null, null), "C", Optional.of("brief-1"));
        assertThat(t).endsWith("Latest ops briefing: brief-1. Please acknowledge.");
    }
}
