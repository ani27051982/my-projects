// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Mapped to HTTP 502 by the API exception handler. */
public class UpstreamException extends RuntimeException {

    public UpstreamException(String message) {
        super(message);
    }

    public UpstreamException(String message, Throwable cause) {
        super(message, cause);
    }
}
