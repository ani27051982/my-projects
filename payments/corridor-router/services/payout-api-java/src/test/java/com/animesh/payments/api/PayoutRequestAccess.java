// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import java.math.BigDecimal;

/** Opens the package-private conversion of PayoutRequest to tests in other packages. */
public final class PayoutRequestAccess {
    private PayoutRequestAccess() {
    }

    private static PayoutRequest request(String tier, String callback) {
        return new PayoutRequest(BigDecimal.ONE, "INR", "EUR", null, tier, "A", "B", callback);
    }

    public static String callback(String value) {
        return request(null, value).toCommand().callbackUrl();
    }

    public static String tier(String value) {
        return request(value, null).toCommand().merchantTier();
    }
}
