// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import com.animesh.payments.outbox.OutboxWriter;
import com.animesh.payments.partner.GuardedPartnerAdapter;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.HeldResolutionRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.payout.RouteDecision;
import com.animesh.payments.payout.RouteDecisionRepository;
import com.animesh.payments.review.ReasonReviewService;
import com.animesh.payments.routing.PolicyClient.Context;
import com.animesh.payments.routing.PolicyClient.Reason;
import com.animesh.payments.routing.PolicyClient.RouteRequest;
import com.animesh.payments.routing.PolicyGuard;
import com.animesh.payments.routing.RouteCandidate;
import com.animesh.payments.routing.RouteEntity;
import com.animesh.payments.routing.RouteRepository;
import com.animesh.payments.routing.RouteSelector;
import com.animesh.payments.routing.RouteSelector.RouteSelection;
import dev.dbos.transact.workflow.Step;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Clock;
import java.time.DayOfWeek;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.ObjectMapper;

/**
 * The steps of the payout saga. A step can run again when the service stops before its result was
 * saved, so each one first looks at what is already stored. Remote calls happen outside
 * transactions. A failing database makes a step wait and try again rather than lose the payout.
 */
@Component
public class PayoutSteps {
    static final ZoneId SENDER_ZONE = ZoneId.of("Asia/Kolkata");
    private static final int TRIES = 8;
    private final RouteRepository routes;
    private final RouteSelector selector;
    private final PolicyGuard policy;
    private final GuardedPartnerAdapter partners;
    private final Pacs008Mapper mapper;
    private final PayoutRepository payouts;
    private final RouteDecisionRepository decisions;
    private final AttemptRepository attempts;
    private final HeldResolutionRepository resolutions;
    private final ReasonReviewService reviews;
    private final OutboxWriter outbox;
    private final TransactionTemplate transaction;
    private final ObjectMapper json;
    private final Clock clock;

    public PayoutSteps(RouteRepository routes, RouteSelector selector, PolicyGuard policy,
            GuardedPartnerAdapter partners, Pacs008Mapper mapper, PayoutRepository payouts,
            RouteDecisionRepository decisions, AttemptRepository attempts, HeldResolutionRepository resolutions,
            ReasonReviewService reviews, OutboxWriter outbox, TransactionTemplate transaction, ObjectMapper json,
            Clock clock) {
        this.routes = routes;
        this.selector = selector;
        this.policy = policy;
        this.partners = partners;
        this.mapper = mapper;
        this.payouts = payouts;
        this.decisions = decisions;
        this.attempts = attempts;
        this.resolutions = resolutions;
        this.reviews = reviews;
        this.outbox = outbox;
        this.transaction = transaction;
        this.json = json;
        this.clock = clock;
    }

    /** Chooses a route and stores the decision and the attempt before anything is sent. */
    @Step(name = "prepare", maxAttempts = TRIES)
    public AttemptPlan prepare(String payoutId, int attemptNo) {
        Payout payout = payout(payoutId);
        Optional<Attempt> existing = attempts.findByPayoutIdAndAttemptNo(payout.getId(), attemptNo);
        if (existing.isPresent()) {
            return plan(existing.get());
        }
        List<RouteEntity> allowed = routes.allowedRoutes(payout.getCorridor(), payout.getAmount());
        if (allowed.isEmpty()) {
            return AttemptPlan.none("No route serves this corridor and amount");
        }
        List<String> tried = attempts.findByPayoutIdOrderByAttemptNo(payout.getId()).stream()
                .map(Attempt::getRouteId).toList();
        Instant now = clock.instant();
        Optional<RouteSelection> selection = selector.select(new RouteRequest(payoutId + "#" + attemptNo,
                context(payout, now), candidates(allowed, tried), tried));
        if (selection.isEmpty()) {
            return AttemptPlan.none("No allowed route is left to try");
        }
        RouteSelection chosen = selection.get();
        return transaction.execute(tx -> {
            RouteDecision decision = decisions.save(new RouteDecision(payout.getId(), attemptNo,
                    chosen.policyVersion(), chosen.mode(), chosen.routeId(),
                    json.writeValueAsString(chosen.propensities()), chosen.explored(),
                    json.writeValueAsString(chosen.inputs()), now));
            return plan(attempts.save(new Attempt(payout.getId(), decision.getId(), attemptNo, chosen.routeId(),
                    Pacs008Mapper.messageId(payout.getId(), attemptNo), now)));
        });
    }

    /** Leaves out partners whose breaker is open, unless that would leave nothing to try. */
    private List<RouteCandidate> candidates(List<RouteEntity> allowed, List<String> tried) {
        List<RouteEntity> healthy = allowed.stream().filter(route -> partners.available(route.getPartner())).toList();
        boolean enough = healthy.stream().anyMatch(route -> !tried.contains(route.getRouteId()));
        return (enough ? healthy : allowed).stream().map(RouteEntity::toCandidate).toList();
    }

    private AttemptPlan plan(Attempt attempt) {
        return new AttemptPlan(attempt.getId().toString(), partnerOf(attempt), null);
    }

    /** Sends the payment, once. If it may have been sent before, the answer is unknown. */
    @Step(name = "send", maxAttempts = TRIES)
    public PartnerResult send(String attemptId) {
        UUID id = UUID.fromString(attemptId);
        boolean mine = Boolean.TRUE.equals(
                transaction.execute(tx -> attempts.markSent(id, clock.instant()) == 1));
        Attempt attempt = attempt(attemptId);
        if (!mine) {
            return attempt.getStatus().isFinal() ? stored(attempt)
                    : PartnerResult.unknown("The service stopped while this payment was being sent", 0);
        }
        Payout payout = payouts.findById(attempt.getPayoutId()).orElseThrow();
        return partners.send(partnerOf(attempt), mapper.map(payout, attempt.getAttemptNo(), clock.instant()));
    }

    private static PartnerResult stored(Attempt attempt) {
        return new PartnerResult(PartnerResult.Status.valueOf(attempt.getStatus().name()),
                attempt.getPartnerReference(), attempt.getReasonText(), attempt.getLatencyMs());
    }

    @Step(name = "checking", maxAttempts = TRIES)
    public void checking(String payoutId, String attemptId) {
        Attempt attempt = attempt(attemptId);
        attempt.unanswered(clock.instant());
        attempts.save(attempt);
        move(payoutId, PayoutStatus.CHECKING, "The partner has not answered; its status is being checked");
    }

    @Step(name = "resumed", maxAttempts = TRIES)
    public void resumed(String payoutId) {
        move(payoutId, PayoutStatus.PROCESSING, null);
    }

    @Step(name = "hold", maxAttempts = TRIES)
    public void hold(String payoutId) {
        move(payoutId, PayoutStatus.HELD, "The partner never answered; an operator is finding out");
    }

    private void move(String payoutId, PayoutStatus status, String reason) {
        transaction.executeWithoutResult(tx -> {
            Payout payout = payout(payoutId);
            payout.moveTo(status, reason, clock.instant());
            payouts.save(payout);
        });
    }

    /**
     * Asks the partner what happened. "Never received" is not enough to move on, because the message
     * may still be on its way: the partner must also confirm that it will refuse it from now on.
     */
    @Step(name = "askStatus", maxAttempts = TRIES)
    public PartnerResult askStatus(String attemptId) {
        Attempt attempt = attempt(attemptId);
        attempt.statusAsked(clock.instant());
        attempts.save(attempt);
        transaction.executeWithoutResult(tx -> {
            Payout payout = payouts.findById(attempt.getPayoutId()).orElseThrow();
            payout.moveTo(payout.getStatus(), payout.getFailureReason(), clock.instant());
            payouts.save(payout);
        });
        String partner = partnerOf(attempt);
        PartnerResult answer = partners.status(partner, attempt.getMessageId());
        return answer.status() == PartnerResult.Status.NOT_FOUND
                ? partners.cancel(partner, attempt.getMessageId()) : answer;
    }

    /** The operator found the payment settled; their partner reference goes on the attempt. */
    @Step(name = "operatorSettled", maxAttempts = TRIES)
    public PartnerResult operatorSettled(String payoutId) {
        String reference = resolutions.findById(UUID.fromString(payoutId)).orElseThrow().getPartnerReference();
        return new PartnerResult(PartnerResult.Status.SETTLED, reference, null, 0);
    }

    /** Stores the final result of an attempt together with its event and any review it needs. */
    @Step(name = "record", maxAttempts = TRIES)
    public void record(String attemptId, PartnerResult result) {
        Attempt before = attempt(attemptId);
        if (before.getStatus().isFinal()) {
            return;
        }
        RouteEntity route = routes.findById(before.getRouteId()).orElseThrow();
        Optional<Reason> reason = policy.reportOutcome(route.getRouteId(), result.status().name(),
                result.latencyMs(), result.reasonText());
        transaction.executeWithoutResult(tx -> {
            Attempt attempt = attempt(attemptId);
            Payout payout = payouts.findById(attempt.getPayoutId()).orElseThrow();
            attempt.apply(result, reason.map(Reason::isoCode).orElse(null),
                    result.settled() ? fee(route, payout.getAmount()) : BigDecimal.ZERO, clock.instant());
            attempts.save(attempt);
            reason.ifPresent(r -> reviews.openIfNeeded(attempt, r));
            outbox.attemptRecorded(payout, attempt, route.getPartner());
        });
    }

    /** Stores the final status with the webhook and the event, in one transaction. */
    @Step(name = "finish", maxAttempts = TRIES)
    public void finish(String payoutId, String status, String reason) {
        transaction.executeWithoutResult(tx -> {
            Payout payout = payout(payoutId);
            if (payout.getStatus().isFinal()) {
                return;
            }
            payout.finish(PayoutStatus.valueOf(status), reason, clock.instant());
            payouts.save(payout);
            outbox.payoutFinished(payout);
        });
    }

    private Payout payout(String payoutId) {
        return payouts.findById(UUID.fromString(payoutId)).orElseThrow();
    }

    private Attempt attempt(String attemptId) {
        return attempts.findById(UUID.fromString(attemptId)).orElseThrow();
    }

    private String partnerOf(Attempt attempt) {
        return routes.findById(attempt.getRouteId()).orElseThrow().getPartner();
    }

    static Context context(Payout payout, Instant now) {
        ZonedDateTime local = now.atZone(SENDER_ZONE);
        boolean weekday = local.getDayOfWeek() != DayOfWeek.SATURDAY
                && local.getDayOfWeek() != DayOfWeek.SUNDAY;
        String purpose = payout.getPurpose() == null ? "OTHER" : payout.getPurpose();
        return new Context(payout.getCorridor(), payout.getAmount().doubleValue(), local.getHour(), weekday,
                purpose, payout.getMerchantTier());
    }

    static BigDecimal fee(RouteEntity route, BigDecimal amount) {
        return amount.multiply(route.getFeeBps()).divide(BigDecimal.valueOf(10_000), 2, RoundingMode.HALF_UP)
                .add(route.getFixedFee());
    }
}
