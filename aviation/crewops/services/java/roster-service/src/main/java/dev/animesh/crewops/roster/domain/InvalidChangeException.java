// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

/** A change that names something the roster does not have, or misses a field. Mapped to 400. */
public class InvalidChangeException extends RuntimeException {

    public InvalidChangeException(String message) {
        super(message);
    }
}
