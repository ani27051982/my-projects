// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

/** Result of re-computing the audit hash chain; {@code brokenAt} is the first bad row id. */
public record ChainStatus(boolean valid, long rows, Long brokenAt) {
}
