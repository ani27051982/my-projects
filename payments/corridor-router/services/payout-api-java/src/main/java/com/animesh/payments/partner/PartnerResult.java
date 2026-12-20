// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

/** A partner's answer to one payment message. */
public record PartnerResult(Status status, String reference, String reasonText, long latencyMs) {
    public enum Status {
        /** Accepted and settled. */
        SETTLED,
        /** Timeout or partner unavailable: another route may be tried. */
        SOFT_FAILED,
        /** The payment itself is wrong (for example a closed account): no other route will help. */
        HARD_FAILED
    }
}
