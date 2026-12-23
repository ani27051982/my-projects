// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.payments.TestFixtures;
import com.animesh.payments.outbox.OutboxWriter;
import com.animesh.payments.partner.GuardedPartnerAdapter;
import com.animesh.payments.partner.Pacs008Mapper;
import com.animesh.payments.partner.PartnerProperties;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.partner.PartnerResult.Status;
import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.AttemptStatus;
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
import dev.dbos.transact.DBOS;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.json.JsonMapper;

/** Every decision of the saga, with the outside world replaced by mocks. */
class PayoutSagaTest {
    private static final String ID = UUID.randomUUID().toString();
    // Saturday 2026-12-19, 20:00 in India.
    private static final Instant NOW = Instant.parse("2026-12-19T14:30:00Z");
    private final RouteRepository routes = mock(RouteRepository.class);
    private final RouteSelector selector = mock(RouteSelector.class);
    private final PolicyGuard policy = mock(PolicyGuard.class);
    private final GuardedPartnerAdapter partners = mock(GuardedPartnerAdapter.class);
    private final PayoutRepository payouts = mock(PayoutRepository.class);
    private final RouteDecisionRepository decisions = mock(RouteDecisionRepository.class);
    private final AttemptRepository attempts = mock(AttemptRepository.class);
    private final OutboxWriter outbox = mock(OutboxWriter.class);
    private final ReasonReviewService reviews = mock(ReasonReviewService.class);
    private final PayoutSteps steps = new PayoutSteps(routes, selector, policy, partners, new Pacs008Mapper(),
            payouts, decisions, attempts, mock(HeldResolutionRepository.class), reviews, outbox,
            new TransactionTemplate(mock(PlatformTransactionManager.class)), JsonMapper.builder().build(),
            Clock.fixed(NOW, ZoneOffset.UTC));
    private final Payout payout = new Payout("m", "k", "h", new BigDecimal("1000"), "INR", "EUR", null, "GOLD",
            "Asha", "ACC", Instant.EPOCH);
    private final Attempt attempt = new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "a", "m-1", NOW);

    private static RouteEntity route(String id, String partner, int bps) {
        return new RouteEntity(id, partner, "SWIFT_GPI", "INR-EUR", BigDecimal.valueOf(bps), BigDecimal.ONE,
                BigDecimal.ONE, new BigDecimal("1000000"), true);
    }

    @BeforeEach
    void setUp() {
        when(payouts.findById(any())).thenReturn(Optional.of(payout));
        when(attempts.findById(any())).thenReturn(Optional.of(attempt));
        when(attempts.save(any())).thenAnswer(call -> call.getArgument(0));
        when(decisions.save(any())).thenAnswer(call -> call.getArgument(0));
        when(routes.findById(any())).thenReturn(Optional.of(route("a", "pa", 10)));
        when(routes.allowedRoutes(anyString(), any())).thenReturn(List.of(route("a", "pa", 10), route("b", "pb", 1)));
        when(partners.available(anyString())).thenReturn(true);
        when(selector.select(any())).thenReturn(
                Optional.of(new RouteSelection("a", Map.of("a", 1.0), "v", "bandit", false, Map.of())));
    }

    private RouteRequest asked() {
        ArgumentCaptor<RouteRequest> request = ArgumentCaptor.forClass(RouteRequest.class);
        verify(selector).select(request.capture());
        return request.getValue();
    }

    @Test
    void preparingStoresTheDecisionBeforeAnythingIsSent() {
        AttemptPlan plan = steps.prepare(ID, 1);
        assertThat(plan.partner()).isEqualTo("pa");
        Context context = asked().context();
        assertThat(context.hour()).as("time in India").isEqualTo(20);
        assertThat(context.weekday()).isFalse();
        assertThat(context.purpose()).isEqualTo("OTHER");
        ArgumentCaptor<RouteDecision> decision = ArgumentCaptor.forClass(RouteDecision.class);
        verify(decisions).save(decision.capture());
        assertThat(decision.getValue().getPropensities()).isEqualTo("{\"a\":1.0}");
        verify(partners, never()).send(anyString(), any());
        assertThat(PayoutSteps.context(payout, Instant.parse("2026-12-20T14:30:00Z")).weekday()).isFalse();
        assertThat(PayoutSteps.context(payout, Instant.parse("2026-12-21T14:30:00Z")).weekday()).isTrue();
    }

    @Test
    void preparingAgainAfterARestartKeepsTheFirstChoice() {
        when(attempts.findByPayoutIdAndAttemptNo(any(), eq(1))).thenReturn(Optional.of(attempt));
        assertThat(steps.prepare(ID, 1).attemptId()).isEqualTo(attempt.getId().toString());
        verify(selector, never()).select(any());
    }

    @Test
    void partnersWithAnOpenBreakerAreLeftOutWhileAnotherIsLeft() {
        when(partners.available("pa")).thenReturn(false);
        steps.prepare(ID, 1);
        assertThat(asked().candidates()).extracting(RouteCandidate::routeId).containsExactly("b");
    }

    @Test
    void aPausedPartnerIsStillBetterThanNone() {
        when(partners.available("pa")).thenReturn(false);
        when(attempts.findByPayoutIdOrderByAttemptNo(any())).thenReturn(
                List.of(new Attempt(UUID.randomUUID(), UUID.randomUUID(), 1, "b", "m", NOW)));
        steps.prepare(ID, 2);
        RouteRequest request = asked();
        assertThat(request.candidates()).extracting(RouteCandidate::routeId).containsExactly("a", "b");
        assertThat(request.exclude()).containsExactly("b");
    }

    @Test
    void withoutARouteThereIsAReasonInstead() {
        when(selector.select(any())).thenReturn(Optional.empty());
        assertThat(steps.prepare(ID, 1).whyNot()).isEqualTo("No allowed route is left to try");
        when(routes.allowedRoutes(anyString(), any())).thenReturn(List.of());
        assertThat(steps.prepare(ID, 1).whyNot()).isEqualTo("No route serves this corridor and amount");
    }

    @Test
    void onlyTheCallerThatMarksTheAttemptSends() {
        when(attempts.markSent(any(), any())).thenReturn(1);
        PartnerResult paid = new PartnerResult(Status.SETTLED, "R", null, 5);
        when(partners.send(eq("pa"), any())).thenReturn(paid);
        assertThat(steps.send(attempt.getId().toString())).isEqualTo(paid);

        when(attempts.markSent(any(), any())).thenReturn(0);
        assertThat(steps.send(attempt.getId().toString()).status()).as("it may have left").isEqualTo(Status.UNKNOWN);
        attempt.apply(paid, null, BigDecimal.ONE, NOW);
        assertThat(steps.send(attempt.getId().toString())).as("the stored answer").isEqualTo(paid);
        verify(partners, times(1)).send(anyString(), any());
    }

    @Test
    void recordingTwiceStoresOneResultAndOneEvent() {
        Reason reason = new Reason("TM01", 0.2, "rules", true);
        when(policy.reportOutcome(anyString(), anyBoolean(), anyLong(), any())).thenReturn(Optional.of(reason));
        PartnerResult soft = new PartnerResult(Status.SOFT_FAILED, null, "timeout", 5);
        steps.record(attempt.getId().toString(), soft);
        steps.record(attempt.getId().toString(), soft);
        assertThat(attempt.getIsoReason()).isEqualTo("TM01");
        assertThat(attempt.getFeeAmount()).isZero();
        verify(outbox, times(1)).attemptRecorded(payout, attempt, "pa");
        verify(reviews).openIfNeeded(attempt, reason);
    }

    @Test
    void aSettledAttemptCostsTheFeeAndTheFixedFee() {
        when(policy.reportOutcome(anyString(), anyBoolean(), anyLong(), any())).thenReturn(Optional.empty());
        steps.record(attempt.getId().toString(), new PartnerResult(Status.SETTLED, "R", null, 5));
        assertThat(attempt.getFeeAmount()).isEqualByComparingTo("2.00");
    }

    @Test
    void finishingTwiceSendsOneResult() {
        steps.finish(ID, "FAILED", "why");
        steps.finish(ID, "COMPLETED", null);
        assertThat(payout.getStatus()).isEqualTo(PayoutStatus.FAILED);
        verify(outbox, times(1)).payoutFinished(payout);
    }

    @Test
    void anOpenResultCannotEndAnAttempt() {
        org.assertj.core.api.Assertions.assertThatThrownBy(() ->
                attempt.apply(PartnerResult.unknown("silent", 1), null, BigDecimal.ZERO, NOW))
                .isInstanceOf(IllegalArgumentException.class);
        assertThat(attempt.getStatus()).isEqualTo(AttemptStatus.PREPARED);
        assertThat(java.util.Arrays.stream(AttemptStatus.values()).filter(AttemptStatus::isFinal))
                .containsExactly(AttemptStatus.SETTLED, AttemptStatus.SOFT_FAILED, AttemptStatus.HARD_FAILED);
    }

    // ---- the order of steps

    private final PayoutSteps scripted = mock(PayoutSteps.class);
    private final DBOS dbos = mock(DBOS.class);
    private final PayoutWorkflow workflow = new PayoutWorkflow(scripted, dbos, TestFixtures.properties(),
            new PartnerProperties(null, null, null, null, null, null, 0, 0,
                    List.of(Duration.ofSeconds(1), Duration.ofSeconds(2)), null));

    private void prepared() {
        when(scripted.prepare(eq(ID), anyInt())).thenAnswer(
                call -> new AttemptPlan("attempt-" + call.getArgument(1), "pa", null));
    }

    @Test
    void threeClearFailuresEndThePayout() {
        prepared();
        when(scripted.send(anyString())).thenReturn(new PartnerResult(Status.SOFT_FAILED, null, "busy", 1));
        assertThat(workflow.run(ID)).isEqualTo("FAILED");
        verify(scripted, times(3)).record(anyString(), any());
        verify(scripted).finish(ID, "FAILED", "Every attempt failed; no route accepted the payout");
    }

    @Test
    void noRouteEndsThePayoutWithTheReason() {
        when(scripted.prepare(ID, 1)).thenReturn(AttemptPlan.none("nothing"));
        assertThat(workflow.run(ID)).isEqualTo("FAILED");
        verify(scripted).finish(ID, "FAILED", "nothing");
    }

    @Test
    void whileTheResultIsUnknownNothingElseIsSent() {
        prepared();
        when(scripted.send("attempt-1")).thenReturn(PartnerResult.unknown("silent", 1));
        when(scripted.askStatus("attempt-1")).thenReturn(PartnerResult.unknown("silent", 1));
        when(dbos.recv(PayoutWorkflow.RESOLUTION, Duration.ofHours(24)))
                .thenReturn(Optional.empty(), Optional.of("NOT_SENT"));
        assertThat(workflow.run(ID)).isEqualTo("FAILED");
        verify(scripted, times(1)).send(anyString());
        verify(scripted, times(2)).askStatus("attempt-1");
        verify(scripted).hold(ID);
        verify(dbos).setEvent(PayoutWorkflow.ANSWER, "CHECKING");
        verify(dbos, times(2)).recv(anyString(), any());
    }

    @Test
    void theSchedulerSweepsAndRefreshes() {
        SagaRunner runner = mock(SagaRunner.class);
        SagaMetrics metrics = mock(SagaMetrics.class);
        SagaScheduler scheduler = new SagaScheduler(runner, metrics);
        scheduler.sweep();
        scheduler.refreshMetrics();
        verify(runner).sweep();
        verify(metrics).refresh();
    }
}
