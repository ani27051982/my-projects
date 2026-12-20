// Author: Animesh Kumar Dubey
package com.animesh.payments.review;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.routing.PolicyClient.Reason;
import java.time.Clock;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** The review queue for failure reasons that the normaliser flagged as uncertain. */
@Service
public class ReasonReviewService {
    /** The ISO 20022 codes the route policy can return; operators pick from the same list. */
    public static final Set<String> ISO_CODES = Set.of("AC01", "AC04", "AC06", "AG01", "AM02", "AM04", "BE01",
            "DUPL", "FF01", "RR04", "TM01", "MS03");
    private final ReasonReviewRepository reviews;
    private final AttemptRepository attempts;
    private final Clock clock;

    public ReasonReviewService(ReasonReviewRepository reviews, AttemptRepository attempts, Clock clock) {
        this.reviews = reviews;
        this.attempts = attempts;
        this.clock = clock;
    }

    public void openIfNeeded(Attempt attempt, Reason reason) {
        if (reason != null && reason.needsReview() && attempt.getReasonText() != null) {
            reviews.save(new ReasonReview(attempt.getId(), attempt.getPayoutId(), attempt.getRouteId(),
                    attempt.getReasonText(), reason.isoCode(), reason.confidence(), reason.source(),
                    clock.instant()));
        }
    }

    public List<ReasonReview> open() {
        return reviews.findTop100ByStatusOrderByCreatedAt(ReasonReview.OPEN);
    }

    @Transactional
    public ReasonReview resolve(UUID id, String isoCode, String operator) {
        if (!ISO_CODES.contains(isoCode)) {
            throw new IllegalArgumentException("Unknown ISO 20022 reason code " + isoCode);
        }
        ReasonReview review = reviews.findById(id).orElseThrow(() -> new ReviewNotFoundException(id));
        if (!ReasonReview.OPEN.equals(review.getStatus())) {
            throw new IllegalStateException("Review " + id + " is already resolved");
        }
        review.resolve(isoCode, operator, clock.instant());
        attempts.findById(review.getAttemptId()).ifPresent(a -> {
            a.resolveReason(isoCode);
            attempts.save(a);
        });
        return reviews.save(review);
    }

    public static class ReviewNotFoundException extends RuntimeException {
        public ReviewNotFoundException(UUID id) {
            super("Review " + id + " was not found");
        }
    }
}
