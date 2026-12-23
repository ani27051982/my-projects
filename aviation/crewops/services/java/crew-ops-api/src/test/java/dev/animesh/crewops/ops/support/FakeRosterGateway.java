// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.support;

import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

import dev.animesh.crewops.ops.client.RosterGateway;
import dev.animesh.crewops.ops.domain.UpstreamException;

/** Programmable stand-in for roster-service. */
public class FakeRosterGateway implements RosterGateway {

    public final AtomicLong version = new AtomicLong(118);
    public final List<ApplyCommand> applied = new CopyOnWriteArrayList<>();
    public final AtomicReference<ApplyResponse> next = new AtomicReference<>();
    public final AtomicReference<Runnable> beforeApply = new AtomicReference<>(() -> { });
    public volatile boolean down;

    public void reset() {
        version.set(118);
        applied.clear();
        next.set(null);
        beforeApply.set(() -> { });
        down = false;
    }

    @Override
    public long currentVersion() {
        if (down) {
            throw new UpstreamException("roster-service unavailable");
        }
        return version.get();
    }

    @Override
    public ApplyResponse apply(ApplyCommand command) {
        beforeApply.get().run();
        applied.add(command);
        ApplyResponse response = next.get();
        return response != null ? response : new ApplyResponse.Applied(version.incrementAndGet());
    }
}
