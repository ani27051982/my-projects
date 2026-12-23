// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

/** A partner's answer about one payment message. */
public record PartnerResult(Status status, String reference, String reasonText, long latencyMs) {
    public enum Status {
        /** Accepted and settled. */
        SETTLED,
        /** Clearly not paid, and another route may be tried: the partner was unavailable or refused it. */
        SOFT_FAILED,
        /** The payment itself is wrong (for example a closed account): no other route will help. */
        HARD_FAILED,
        /** No answer, or still in process. The money may have moved, so nothing else may be sent. */
        UNKNOWN,
        /** Answer to a status request: the partner has never seen this message. */
        NOT_FOUND
    }

    public static PartnerResult unknown(String why, long latencyMs) {
        return new PartnerResult(Status.UNKNOWN, null, why, latencyMs);
    }

    public static PartnerResult notSent(String why) {
        return new PartnerResult(Status.SOFT_FAILED, null, why, 0);
    }

    public boolean settled() {
        return status == Status.SETTLED;
    }

    /** True when the partner has said clearly what happened to the payment. */
    public boolean conclusive() {
        return status == Status.SETTLED || status == Status.SOFT_FAILED || status == Status.HARD_FAILED;
    }
}
