// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/**
 * A dependency is protected right now (circuit open or bulkhead full), so the call was not made.
 * Mapped to HTTP 503 with Retry-After; the caller may try again shortly.
 */
public class DegradedException extends UpstreamException {

    public DegradedException(String message, Throwable cause) {
        super(message, cause);
    }
}
