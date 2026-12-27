// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;

import org.springframework.stereotype.Component;

import dev.animesh.crewops.common.events.BriefingReady;

/** Remembers the latest ops briefing so crew messages can point to it. Partitions are read in any order, so time decides. */
@Component
public class BriefingTracker {

    private final AtomicReference<BriefingReady> latest = new AtomicReference<>();

    public void note(BriefingReady briefing) {
        latest.accumulateAndGet(briefing,
                (old, now) -> old != null && old.occurredAt().isAfter(now.occurredAt()) ? old : now);
    }

    public Optional<String> latest() {
        return Optional.ofNullable(latest.get()).map(BriefingReady::briefingId);
    }
}
