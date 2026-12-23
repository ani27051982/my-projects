// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

/**
 * A broken rule. {@code dutyId} names the duty period that broke it (a pairing id in roster data).
 */
public record Violation(String code, String dutyId, String detail) {
}
