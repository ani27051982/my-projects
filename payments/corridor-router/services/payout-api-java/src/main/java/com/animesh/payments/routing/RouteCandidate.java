// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import com.fasterxml.jackson.annotation.JsonProperty;

/** A route as the policy service sees it. */
public record RouteCandidate(
        @JsonProperty("route_id") String routeId,
        @JsonProperty("partner") String partner,
        @JsonProperty("rail") String rail,
        @JsonProperty("fee_bps") double feeBps,
        @JsonProperty("fixed_fee") double fixedFee,
        @JsonProperty("nominal_hours") double nominalHours) {

    /** Fee plus fixed charge as basis points of the amount: what a price list alone shows. */
    public double quotedCostBps(double amount) {
        return feeBps + fixedFee / Math.max(amount, 1.0) * 10_000;
    }
}
