// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.animesh.payments.orchestration.RouteOrchestrator;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.PartnerAdapter;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import com.animesh.payments.payout.RouteDecision;
import com.animesh.payments.payout.RouteDecisionRepository;
import com.animesh.payments.routing.PolicyClient;
import com.animesh.payments.routing.RouteEntity;
import com.animesh.payments.routing.RouteRepository;
import com.animesh.payments.routing.RouteSelector;
import com.animesh.payments.routing.RouteSelector.RouteSelection;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.json.JsonMapper;

class OrchestratorTest {
    private final RouteRepository routes = mock(RouteRepository.class);
    private final RouteSelector selector = mock(RouteSelector.class);
    private final PolicyClient policy = mock(PolicyClient.class);
    private final PartnerAdapter partners = mock(PartnerAdapter.class);
    private final PayoutRepository payouts = mock(PayoutRepository.class);
    private final RouteDecisionRepository decisions = mock(RouteDecisionRepository.class);
    private final AttemptRepository attempts = mock(AttemptRepository.class);
    private final com.animesh.payments.review.ReasonReviewService reviews =
            mock(com.animesh.payments.review.ReasonReviewService.class);
    private final com.animesh.payments.events.EventPublisher events =
            mock(com.animesh.payments.events.EventPublisher.class);
    // Saturday 2026-12-19, 20:00 in India.
    private final Clock clock = Clock.fixed(Instant.parse("2026-12-19T14:30:00Z"), ZoneOffset.UTC);
    private RouteOrchestrator orchestrator;

    @BeforeEach
    void setUp() {
        orchestrator = new RouteOrchestrator(routes, selector, policy, partners, new Pacs008Mapper(), payouts,
                decisions, attempts, reviews, events, JsonMapper.builder().build(), clock,
                TestFixtures.properties());
        when(attempts.save(any())).thenAnswer(i -> i.getArgument(0));
        when(payouts.save(any())).thenAnswer(i -> i.getArgument(0));
        when(decisions.save(any())).thenAnswer(i -> i.getArgument(0));
        when(routes.allowedRoutes(anyString(), any())).thenReturn(List.of(
                new RouteEntity("a", "pa", "SWIFT_GPI", "INR-EUR", BigDecimal.TEN, BigDecimal.ONE, BigDecimal.TEN,
                        new BigDecimal("1000000"), true),
                new RouteEntity("b", "pb", "SEPA_INST", "INR-EUR", BigDecimal.ONE, BigDecimal.ONE, BigDecimal.ONE,
                        new BigDecimal("1000000"), true)));
        when(policy.reportOutcome(anyString(), anyBoolean(), anyLong(), any())).thenReturn(new PolicyClient.Reason("TM01", 0.9, "rules", false));
    }

    private static RouteSelection pick(String route) {
        return new RouteSelection(route, Map.of(route, 1.0), "v", "bandit", false);
    }

    @Test
    void contextUsesIndiaTimeAndFeesRound() {
        Payout payout = UnitTests.payout("ACC", "1000");
        var ctx = callContext(payout);
        assertThat(ctx.hour()).isEqualTo(20);
        assertThat(ctx.weekday()).isFalse();
        assertThat(ctx.purpose()).isEqualTo("FAMILY");
    }

    private PolicyClient.Context callContext(Payout payout) {
        when(selector.select(any())).thenAnswer(i -> {
            PolicyClient.RouteRequest r = i.getArgument(0);
            captured = r.context();
            return Optional.empty();
        });
        orchestrator.execute(payout);
        return captured;
    }

    private PolicyClient.Context captured;

    @Test
    void allSoftFailuresExhaustAttempts() {
        when(selector.select(any())).thenReturn(Optional.of(pick("a")), Optional.of(pick("b")),
                Optional.of(pick("a")));
        when(partners.send(anyString(), any())).thenReturn(
                new PartnerResult(PartnerResult.Status.SOFT_FAILED, null, "timeout", 10));
        Payout result = orchestrator.execute(UnitTests.payout("ACC", "1000"));
        assertThat(result.getStatus()).isEqualTo(PayoutStatus.FAILED);
        assertThat(result.getFailureReason()).startsWith("Every attempt failed");
    }

    @Test
    void noRoutesMeansFailure() {
        when(routes.allowedRoutes(anyString(), any())).thenReturn(List.of());
        Payout result = orchestrator.execute(UnitTests.payout("ACC", "1000"));
        assertThat(result.getStatus()).isEqualTo(PayoutStatus.FAILED);
        assertThat(result.getFailureReason()).isEqualTo("No route serves this corridor and amount");
    }

    @Test
    void settledAttemptChargesFee() {
        when(selector.select(any())).thenReturn(Optional.of(pick("b")));
        when(partners.send(anyString(), any())).thenReturn(
                new PartnerResult(PartnerResult.Status.SETTLED, "REF", null, 10));
        Payout p = new Payout("m", "k", "h", new BigDecimal("1000"), "INR", "EUR", null, "GOLD", "A", "ACC",
                Instant.EPOCH);
        assertThat(orchestrator.execute(p).getStatus()).isEqualTo(PayoutStatus.COMPLETED);
        var saved = org.mockito.ArgumentCaptor.forClass(com.animesh.payments.payout.Attempt.class);
        org.mockito.Mockito.verify(attempts).save(saved.capture());
        assertThat(saved.getValue().getFeeAmount()).isEqualByComparingTo("1.10");
        var decision = org.mockito.ArgumentCaptor.forClass(RouteDecision.class);
        org.mockito.Mockito.verify(decisions).save(decision.capture());
        assertThat(decision.getValue().getPropensities()).isEqualTo("{\"b\":1.0}");
    }
}
