// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Mapped to HTTP 409 by the API exception handler. */
public class ConflictException extends RuntimeException {

    public ConflictException(String message) {
        super(message);
    }
}
