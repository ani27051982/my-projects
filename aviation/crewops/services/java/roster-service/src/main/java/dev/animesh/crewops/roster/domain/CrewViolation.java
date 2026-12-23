// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.domain;

/** A guard violation for one crew, as returned in a 422 body. */
public record CrewViolation(String crewId, String code, String detail) {
}
