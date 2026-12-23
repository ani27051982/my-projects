// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

/** Mapped to 404. */
public class CrewNotFoundException extends RuntimeException {

    public CrewNotFoundException(String crewId) {
        super("unknown crew " + crewId);
    }
}
