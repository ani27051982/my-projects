// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import com.animesh.payments.partner.PartnerResult;

/** Where one attempt stands. The step from PREPARED to SENT happens once, before the partner is called. */
public enum AttemptStatus {
    PREPARED, SENT, UNKNOWN, SETTLED, SOFT_FAILED, HARD_FAILED;

    public boolean isFinal() {
        return this == SETTLED || this == SOFT_FAILED || this == HARD_FAILED;
    }

    /** The final status for a partner's clear answer; there is none for "unknown" or "not found". */
    static AttemptStatus of(PartnerResult result) {
        if (!result.conclusive()) {
            throw new IllegalArgumentException("An open result cannot end an attempt: " + result.status());
        }
        return valueOf(result.status().name());
    }
}
