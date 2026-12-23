// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Mapped to HTTP 404 by the API exception handler. */
public class NotFoundException extends RuntimeException {

    public NotFoundException(String message) {
        super(message);
    }
}
