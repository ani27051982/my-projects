// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Instant;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.common.events.BriefingReady;

class BriefingTrackerTest {

    private static final Instant NOW = Instant.parse("2026-06-01T12:00:00Z");

    private final BriefingTracker tracker = new BriefingTracker();

    private static BriefingReady briefing(String id, Instant at) {
        return new BriefingReady("e-" + id, at, id, "shift-1", 1, true, false);
    }

    @Test
    void anOlderBriefingReadLaterDoesNotReplaceTheNewest() {
        assertThat(tracker.latest()).isEmpty();
        tracker.note(briefing("new", NOW));
        tracker.note(briefing("old", NOW.minusSeconds(60)));
        assertThat(tracker.latest()).contains("new");
        tracker.note(briefing("newer", NOW.plusSeconds(60)));
        assertThat(tracker.latest()).contains("newer");
    }
}
