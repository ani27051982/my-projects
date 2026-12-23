// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.domain;

/** Mapped to 409: only a SENT message can be acknowledged. */
public class NotAcknowledgeableException extends RuntimeException {

    public NotAcknowledgeableException(String messageId, MessageStatus status) {
        super("message " + messageId + " is " + status + " and cannot be acknowledged");
    }
}
