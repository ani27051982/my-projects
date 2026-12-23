// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Mapped to HTTP 400 by the API exception handler. */
public class BadRequestException extends RuntimeException {

    public BadRequestException(String message) {
        super(message);
    }
}
