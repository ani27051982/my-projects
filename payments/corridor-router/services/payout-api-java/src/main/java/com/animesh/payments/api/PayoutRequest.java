// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import com.animesh.payments.payout.PayoutService.NewPayout;
import jakarta.validation.constraints.DecimalMax;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Digits;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;

/**
 * Body of POST /api/v1/payouts.
 *
 * @param amount what the beneficiary receives, in {@code targetCurrency}. Nothing is converted here:
 *     2500 with INR to EUR pays out 2,500 euros, not 2,500 rupees.
 * @param sourceCurrency the currency the merchant pays in; with the target it names the corridor
 */
public record PayoutRequest(
        @NotNull @DecimalMin("1.00") @DecimalMax("10000000.00") @Digits(integer = 10, fraction = 2)
        BigDecimal amount,
        @NotNull @Pattern(regexp = "[A-Z]{3}") String sourceCurrency,
        @NotNull @Pattern(regexp = "[A-Z]{3}") String targetCurrency,
        @Pattern(regexp = "[A-Z_]{2,16}") String purpose,
        @Pattern(regexp = "STANDARD|GOLD|PLATINUM") String merchantTier,
        @NotBlank @Size(max = 140) String beneficiaryName,
        @NotBlank @Size(max = 64) @Pattern(regexp = "[A-Za-z0-9-]+") String beneficiaryAccount,
        @Size(max = 500) String callbackUrl) {

    NewPayout toCommand() {
        return new NewPayout(amount, sourceCurrency, targetCurrency, purpose,
                merchantTier == null ? "STANDARD" : merchantTier, beneficiaryName.strip(), beneficiaryAccount,
                callbackUrl == null || callbackUrl.isBlank() ? null : callbackUrl.strip());
    }
}
