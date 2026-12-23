// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Mapped to HTTP 403 by the API exception handler. */
public class ForbiddenException extends RuntimeException {

    public ForbiddenException(String message) {
        super(message);
    }
}
