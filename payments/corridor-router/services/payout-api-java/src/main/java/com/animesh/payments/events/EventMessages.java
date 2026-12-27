// Author: Animesh Kumar Dubey
package com.animesh.payments.events;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptStatus;
import com.animesh.payments.payout.Payout;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.UUID;

/**
 * Event bodies, kept free of beneficiary names and account numbers. Version 2 adds an event id, so
 * a consumer can drop a repeat, and the amount and fee that the analytics store needs. Both are in
 * {@code amountCurrency}, the currency the beneficiary receives.
 */
public final class EventMessages {
    private static final int VERSION = 2;

    private EventMessages() {
    }

    public record AttemptOutcome(int schemaVersion, UUID eventId, UUID payoutId, int attemptNo, String corridor,
            String routeId, String partner, boolean success, String status, long latencyMs, String isoReason,
            BigDecimal amount, String amountCurrency, BigDecimal feeAmount, Instant occurredAt) {
        public static AttemptOutcome of(UUID eventId, Payout payout, Attempt attempt, String partner, Instant now) {
            return new AttemptOutcome(VERSION, eventId, payout.getId(), attempt.getAttemptNo(), payout.getCorridor(),
                    attempt.getRouteId(), partner, attempt.getStatus() == AttemptStatus.SETTLED,
                    attempt.getStatus().name(), attempt.getLatencyMs(), attempt.getIsoReason(), payout.getAmount(),
                    payout.getAmountCurrency(), attempt.getFeeAmount(), now);
        }
    }

    public record PayoutFinished(int schemaVersion, UUID eventId, UUID payoutId, String merchantId, String corridor,
            String status, String failureReason, BigDecimal amount, String amountCurrency, Instant occurredAt) {
        public static PayoutFinished of(UUID eventId, Payout payout, Instant now) {
            return new PayoutFinished(VERSION, eventId, payout.getId(), payout.getMerchantId(), payout.getCorridor(),
                    payout.getStatus().name(), payout.getFailureReason(), payout.getAmount(),
                    payout.getAmountCurrency(), now);
        }
    }
}
