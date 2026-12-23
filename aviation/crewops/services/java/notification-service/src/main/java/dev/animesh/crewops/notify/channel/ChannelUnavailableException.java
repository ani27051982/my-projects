// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

/**
 * The channel is protected right now (circuit open or bulkhead full), so the message was not tried.
 * The relay keeps it PENDING without counting a try.
 */
public class ChannelUnavailableException extends DeliveryException {

    public ChannelUnavailableException(String message, Throwable cause) {
        super(message);
        initCause(cause);
    }
}
