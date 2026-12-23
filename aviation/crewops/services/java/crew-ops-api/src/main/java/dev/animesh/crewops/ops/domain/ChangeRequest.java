// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.domain;

import java.time.Instant;

/** ops.change_request. subject is "rule_set_id:version" or "model:version". */
public record ChangeRequest(String requestId, ChangeRequestKind kind, String subject, String requestedBy,
                            String approvedBy, String status, Instant createdAt) {

    /** Splits the subject at its last colon into name and version. */
    public static String[] split(String subject) {
        int at = subject == null ? -1 : subject.lastIndexOf(':');
        if (at <= 0 || at == subject.length() - 1) {
            throw new BadRequestException("subject must look like name:version");
        }
        return new String[]{subject.substring(0, at), subject.substring(at + 1)};
    }
}
