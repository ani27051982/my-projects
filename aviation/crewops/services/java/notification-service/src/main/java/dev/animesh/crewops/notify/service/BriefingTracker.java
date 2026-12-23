// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import java.util.Optional;
import java.util.concurrent.atomic.AtomicReference;

import org.springframework.stereotype.Component;

/** Remembers the latest ops briefing id so crew messages can point to it. */
@Component
public class BriefingTracker {

    private final AtomicReference<String> latest = new AtomicReference<>();

    public void note(String briefingId) {
        latest.set(briefingId);
    }

    public Optional<String> latest() {
        return Optional.ofNullable(latest.get());
    }
}
