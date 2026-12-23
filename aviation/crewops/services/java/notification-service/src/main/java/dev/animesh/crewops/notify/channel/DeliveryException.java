// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

/** The channel could not deliver this time; the relay retries with back-off. */
public class DeliveryException extends Exception {

    public DeliveryException(String message) {
        super(message);
    }
}
