// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import com.animesh.payments.payout.PayoutService.PayoutNotFoundException;
import com.animesh.payments.saga.SagaRunner;
import java.time.Clock;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

/** Payouts whose partner never answered. An operator finds out what happened and records it here. */
@Service
public class HeldPayoutService {
    private final PayoutRepository payouts;
    private final HeldResolutionRepository resolutions;
    private final SagaRunner sagas;
    private final Clock clock;

    public HeldPayoutService(PayoutRepository payouts, HeldResolutionRepository resolutions, SagaRunner sagas,
            Clock clock) {
        this.payouts = payouts;
        this.resolutions = resolutions;
        this.sagas = sagas;
        this.clock = clock;
    }

    public List<Payout> held() {
        return payouts.findTop100ByStatusOrderByUpdatedAt(PayoutStatus.HELD);
    }

    /**
     * Stores the finding first and then tells the saga, so nothing is lost in between: the same
     * request can be sent again, and the sweep repeats it too. A different finding is refused.
     */
    public HeldResolution resolve(UUID payoutId, String outcome, String reason, String partnerReference,
            String operator) {
        Payout payout = payouts.findById(payoutId).orElseThrow(() -> new PayoutNotFoundException(payoutId));
        Optional<HeldResolution> earlier = resolutions.findById(payoutId);
        if (earlier.isEmpty() && payout.getStatus() != PayoutStatus.HELD) {
            throw new IllegalStateException("Payout " + payoutId + " is not held");
        }
        HeldResolution resolution = earlier.orElseGet(() ->
                store(new HeldResolution(payoutId, outcome, reason, partnerReference, operator, clock.instant())));
        if (!resolution.getOutcome().equals(outcome)) {
            throw new IllegalStateException("Payout " + payoutId + " was already resolved as "
                    + resolution.getOutcome() + " by " + resolution.getResolvedBy());
        }
        sagas.resolve(resolution);
        return resolution;
    }

    private HeldResolution store(HeldResolution resolution) {
        try {
            return resolutions.saveAndFlush(resolution);
        } catch (DataIntegrityViolationException race) {
            return resolutions.findById(resolution.getId()).orElseThrow(() -> race); // another operator was first
        }
    }
}
