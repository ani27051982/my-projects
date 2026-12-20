// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.config.CorridorProperties;
import java.math.BigDecimal;
import java.util.Map;
import java.util.SplittableRandom;
import org.springframework.stereotype.Component;

/**
 * Stands in for real partners in local runs and tests. Each partner has a base success rate;
 * large amounts hurt some of them, the same shape as the Python simulator. Results are
 * deterministic for a given message, so tests and demos repeat exactly.
 *
 * <p>Test accounts: an account starting with TEST-CLOSED always fails hard (closed account);
 * one starting with TEST-SOFT-FIRST fails softly on the first attempt only.
 */
@Component
public class SimulatedPartnerAdapter implements PartnerAdapter {
    private static final Map<String, Double> BASE_SUCCESS = Map.of(
            "atlas-bank", 0.93, "harbor-fx", 0.90, "summit-rails", 0.95,
            "meridian-pay", 0.91, "orbit-wallet", 0.88);
    private static final BigDecimal LARGE = new BigDecimal("5000");
    private final long seed;

    public SimulatedPartnerAdapter(CorridorProperties properties) {
        this.seed = properties.simulation() == null ? 42 : properties.simulation().seed();
    }

    @Override
    public PartnerResult send(String partner, Pacs008Message message) {
        SplittableRandom random = new SplittableRandom(seed ^ message.messageId().hashCode());
        long latency = 150 + random.nextLong(900);
        String account = message.creditorAccount();
        if (account.startsWith("TEST-CLOSED")) {
            return new PartnerResult(PartnerResult.Status.HARD_FAILED, null,
                    "Beneficiary account closed", latency);
        }
        if (account.startsWith("TEST-SOFT-FIRST") && message.messageId().endsWith("-1")) {
            return new PartnerResult(PartnerResult.Status.SOFT_FAILED, null,
                    "TIMEOUT waiting for correspondent ack", latency);
        }
        double success = BASE_SUCCESS.getOrDefault(partner, 0.85);
        if (message.amount().compareTo(LARGE) > 0
                && ("harbor-fx".equals(partner) || "orbit-wallet".equals(partner))) {
            success -= 0.3;
        }
        if (random.nextDouble() < success) {
            return new PartnerResult(PartnerResult.Status.SETTLED,
                    partner.toUpperCase() + "-" + Long.toHexString(random.nextLong()), null, latency);
        }
        boolean soft = random.nextDouble() < 0.7;
        return soft
                ? new PartnerResult(PartnerResult.Status.SOFT_FAILED, null, "Scheme unavailable, try later",
                        latency)
                : new PartnerResult(PartnerResult.Status.HARD_FAILED, null,
                        "Account number does not exist", latency);
    }
}
