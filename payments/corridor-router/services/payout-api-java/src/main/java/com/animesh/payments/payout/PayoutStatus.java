// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

public enum PayoutStatus {
    /** Compliance refused the payout before any route was tried. */
    REJECTED,
    /** A route is being tried. */
    PROCESSING,
    /** A partner did not answer. Its status is being asked for, and no other partner is tried. */
    CHECKING,
    /** The partner never answered the status requests either. An operator has to find out. */
    HELD,
    /** A partner accepted and settled the payout. */
    COMPLETED,
    /** Every allowed route was tried or a hard failure stopped the payout. */
    FAILED;

    public boolean isFinal() {
        return this == REJECTED || this == COMPLETED || this == FAILED;
    }
}
