// Author: Animesh Kumar Dubey
package com.animesh.payments.events;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.partner.PartnerResult;
import java.time.Instant;
import java.util.UUID;

/** Event bodies, kept free of beneficiary names and account numbers. */
public final class EventMessages {
    private EventMessages() {
    }

    public record AttemptOutcome(int schemaVersion, UUID payoutId, int attemptNo, String corridor, String routeId,
            String partner, boolean success, String status, long latencyMs, String isoReason, Instant occurredAt) {
        public static AttemptOutcome of(Payout payout, Attempt attempt, String partner, Instant now) {
            return new AttemptOutcome(1, payout.getId(), attempt.getAttemptNo(), payout.getCorridor(),
                    attempt.getRouteId(), partner, attempt.getStatus() == PartnerResult.Status.SETTLED,
                    attempt.getStatus().name(), attempt.getLatencyMs(), attempt.getIsoReason(), now);
        }
    }

    public record PayoutFinished(int schemaVersion, UUID payoutId, String merchantId, String corridor,
            String status, String failureReason, Instant occurredAt) {
        public static PayoutFinished of(Payout payout, Instant now) {
            return new PayoutFinished(1, payout.getId(), payout.getMerchantId(), payout.getCorridor(),
                    payout.getStatus().name(), payout.getFailureReason(), now);
        }
    }
}
