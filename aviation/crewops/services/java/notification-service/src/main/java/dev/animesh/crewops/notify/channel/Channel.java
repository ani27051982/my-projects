// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

import dev.animesh.crewops.notify.domain.CrewMessage;

/** A way to reach a crew member (SMS, push, e-mail...). Only the sandbox exists in this project. */
public interface Channel {

    String name();

    void deliver(CrewMessage message) throws DeliveryException;
}
