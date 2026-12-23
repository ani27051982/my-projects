// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

import java.util.List;
import java.util.Set;
import java.util.concurrent.ConcurrentLinkedDeque;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.domain.CrewMessage;

/**
 * Logs and records each message instead of sending it. Crews listed in
 * crewops.notify.sandbox.fail-crews are treated as unreachable so retries can be demonstrated.
 */
@Component
public class SandboxChannel implements Channel {

    private static final Logger log = LoggerFactory.getLogger(SandboxChannel.class);
    private static final int KEEP = 1_000;

    private final Set<String> failCrews;
    private final ConcurrentLinkedDeque<CrewMessage> delivered = new ConcurrentLinkedDeque<>();

    public SandboxChannel(NotifyProperties props) {
        this.failCrews = Set.copyOf(props.sandbox().failCrews());
    }

    @Override
    public String name() {
        return CrewMessage.SANDBOX;
    }

    @Override
    public void deliver(CrewMessage message) throws DeliveryException {
        if (failCrews.contains(message.crewId())) {
            throw new DeliveryException("sandbox cannot reach " + message.crewId());
        }
        log.info("[sandbox] to {}: {}", message.crewId(), message.text());
        delivered.addFirst(message);
        while (delivered.size() > KEEP) {
            delivered.pollLast();
        }
    }

    /** Most recent first. */
    public List<CrewMessage> delivered() {
        return List.copyOf(delivered);
    }
}
