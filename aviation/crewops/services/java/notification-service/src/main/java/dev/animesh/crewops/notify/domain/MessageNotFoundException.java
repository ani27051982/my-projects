// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.domain;

/** Mapped to 404. */
public class MessageNotFoundException extends RuntimeException {

    public MessageNotFoundException(String messageId) {
        super("unknown message " + messageId);
    }
}
