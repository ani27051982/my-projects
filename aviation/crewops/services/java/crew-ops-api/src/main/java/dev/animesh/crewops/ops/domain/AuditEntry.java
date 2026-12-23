// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.time.Instant;

import tools.jackson.databind.JsonNode;

/** One row of the append-only audit log. */
public record AuditEntry(long id, Instant at, String actor, String action, String subject, JsonNode detail,
                         String prevHash, String hash) {
}
