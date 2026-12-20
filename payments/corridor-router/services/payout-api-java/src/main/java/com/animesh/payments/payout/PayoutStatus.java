// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

public enum PayoutStatus {
    /** Compliance refused the payout before any route was tried. */
    REJECTED,
    /** A route is being tried. */
    PROCESSING,
    /** A partner accepted and settled the payout. */
    COMPLETED,
    /** Every allowed route was tried or a hard failure stopped the payout. */
    FAILED
}
