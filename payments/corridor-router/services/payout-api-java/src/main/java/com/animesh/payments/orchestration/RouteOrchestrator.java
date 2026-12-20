// Author: Animesh Kumar Dubey
package com.animesh.payments.orchestration;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.events.EventPublisher;
import com.animesh.payments.review.ReasonReviewService;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.Pacs008Message;
import com.animesh.payments.partner.PartnerAdapter;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.payout.RouteDecision;
import com.animesh.payments.payout.RouteDecisionRepository;
import com.animesh.payments.routing.PolicyClient;
import com.animesh.payments.routing.PolicyClient.Context;
import com.animesh.payments.routing.PolicyClient.Reason;
import com.animesh.payments.routing.PolicyClient.RouteRequest;
import com.animesh.payments.routing.RouteCandidate;
import com.animesh.payments.routing.RouteEntity;
import com.animesh.payments.routing.RouteRepository;
import com.animesh.payments.routing.RouteSelector;
import com.animesh.payments.routing.RouteSelector.RouteSelection;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.Clock;
import java.time.DayOfWeek;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;
import tools.jackson.databind.ObjectMapper;

/**
 * Executes a payout: ask for a route, send the payment, record the attempt, and cascade to the
 * next allowed route after a soft failure. A hard failure stops at once, because another route
 * cannot fix a wrong or closed account.
 */
@Service
public class RouteOrchestrator {
    static final ZoneId SENDER_ZONE = ZoneId.of("Asia/Kolkata");
    private final RouteRepository routes;
    private final RouteSelector selector;
    private final PolicyClient policy;
    private final PartnerAdapter partners;
    private final Pacs008Mapper mapper;
    private final PayoutRepository payouts;
    private final RouteDecisionRepository decisions;
    private final AttemptRepository attempts;
    private final ObjectMapper json;
    private final ReasonReviewService reviews;
    private final EventPublisher events;
    private final Clock clock;
    private final int maxAttempts;

    public RouteOrchestrator(RouteRepository routes, RouteSelector selector, PolicyClient policy,
            PartnerAdapter partners, Pacs008Mapper mapper, PayoutRepository payouts,
            RouteDecisionRepository decisions, AttemptRepository attempts, ReasonReviewService reviews,
            EventPublisher events, ObjectMapper json, Clock clock, CorridorProperties properties) {
        this.routes = routes;
        this.selector = selector;
        this.policy = policy;
        this.partners = partners;
        this.mapper = mapper;
        this.payouts = payouts;
        this.decisions = decisions;
        this.attempts = attempts;
        this.reviews = reviews;
        this.events = events;
        this.json = json;
        this.clock = clock;
        this.maxAttempts = properties.routing().maxAttempts();
    }

    public Payout execute(Payout payout) {
        Map<String, RouteEntity> allowed = routes.allowedRoutes(payout.getCorridor(), payout.getAmount())
                .stream().collect(Collectors.toMap(RouteEntity::getRouteId, Function.identity()));
        if (allowed.isEmpty()) {
            return finish(payout, PayoutStatus.FAILED, "No route serves this corridor and amount");
        }
        List<RouteCandidate> candidates = allowed.values().stream()
                .map(RouteEntity::toCandidate)
                .sorted(java.util.Comparator.comparing(RouteCandidate::routeId))
                .toList();
        List<String> tried = new ArrayList<>();
        for (int attemptNo = 1; attemptNo <= maxAttempts; attemptNo++) {
            Instant now = clock.instant();
            RouteRequest request = new RouteRequest(payout.getId() + "#" + attemptNo,
                    context(payout, now), candidates, List.copyOf(tried));
            Optional<RouteSelection> selection = selector.select(request);
            if (selection.isEmpty()) {
                return finish(payout, PayoutStatus.FAILED, "No allowed route is left to try");
            }
            RouteSelection chosen = selection.get();
            RouteDecision decision = decisions.save(new RouteDecision(payout.getId(), attemptNo,
                    chosen.policyVersion(), chosen.mode(), chosen.routeId(),
                    json.writeValueAsString(chosen.propensities()), chosen.explored(), now));
            RouteEntity route = allowed.get(chosen.routeId());
            Pacs008Message message = mapper.map(payout, attemptNo, payout.getMerchantId(), now);
            PartnerResult result = partners.send(route.getPartner(), message);
            boolean settled = result.status() == PartnerResult.Status.SETTLED;
            Reason reason = policy.reportOutcome(route.getRouteId(), settled, result.latencyMs(),
                    result.reasonText());
            Attempt attempt = attempts.save(new Attempt(payout.getId(), decision.getId(), attemptNo,
                    route.getRouteId(), result, reason == null ? null : reason.isoCode(),
                    settled ? fee(route, payout.getAmount()) : BigDecimal.ZERO, now));
            reviews.openIfNeeded(attempt, reason);
            events.attemptRecorded(payout, attempt, route.getPartner());
            switch (result.status()) {
                case SETTLED:
                    return finish(payout, PayoutStatus.COMPLETED, null);
                case HARD_FAILED:
                    return finish(payout, PayoutStatus.FAILED,
                            "Rejected by " + route.getPartner() + ": " + result.reasonText());
                default:
                    tried.add(route.getRouteId());
            }
        }
        return finish(payout, PayoutStatus.FAILED, "Every attempt failed; no route accepted the payout");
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

    private Payout finish(Payout payout, PayoutStatus status, String reason) {
        payout.finish(status, reason, clock.instant());
        return payouts.save(payout);
    }
}
