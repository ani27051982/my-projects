// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.web.client.RestClient;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.retry.RetryConfig;
import io.github.resilience4j.timelimiter.TimeLimiter;
import io.github.resilience4j.timelimiter.TimeLimiterConfig;

import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyCommand;
import dev.animesh.crewops.ops.client.RosterGateway.ApplyResponse;
import dev.animesh.crewops.ops.client.RosterStandIn.Reply;
import dev.animesh.crewops.ops.domain.DegradedException;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * crew-ops-api to roster-service under Resilience4j, against a real HTTP stand-in for
 * roster-service: breaker open, fast 503 answer, half-open and closed again; retries only for
 * idempotent calls; time limit; bulkhead full.
 */
class ResilientRosterGatewayTest {

    private static final ApplyCommand COMMAND = new ApplyCommand("opt-1", "sc-1", 118, "ops-anna",
            List.of(Change.reserve("P-0412", "C-041", "R-007")));

    private final ExecutorService executor = Executors.newVirtualThreadPerTaskExecutor();
    private final RosterStandIn roster = newStandIn();

    private final CircuitBreaker breaker = CircuitBreaker.of("roster-service", CircuitBreakerConfig.custom()
            .slidingWindowSize(4).minimumNumberOfCalls(4).failureRateThreshold(50)
            .waitDurationInOpenState(Duration.ofMillis(300)).permittedNumberOfCallsInHalfOpenState(2)
            .automaticTransitionFromOpenToHalfOpenEnabled(true)
            .recordExceptions(UpstreamException.class, TimeoutException.class)
            .ignoreExceptions(DegradedException.class, BulkheadFullException.class)
            .build());
    private final Retry retry = Retry.of("roster-service", RetryConfig.custom().maxAttempts(3)
            .waitDuration(Duration.ofMillis(10)).retryExceptions(UpstreamException.class, TimeoutException.class).build());
    private final TimeLimiter timeLimiter = TimeLimiter.of(TimeLimiterConfig.custom()
            .timeoutDuration(Duration.ofMillis(500)).cancelRunningFuture(true).build());
    private final Bulkhead bulkhead = Bulkhead.of("roster-service", BulkheadConfig.custom()
            .maxConcurrentCalls(2).maxWaitDuration(Duration.ZERO).build());

    @AfterEach
    void tearDown() {
        roster.close();
        executor.close();
    }

    private ResilientRosterGateway gateway() {
        return gateway(new HttpRosterGateway(RestClient.builder(), roster.url(), "tok"));
    }

    private ResilientRosterGateway gateway(RosterGateway delegate) {
        return new ResilientRosterGateway(delegate, breaker, bulkhead, timeLimiter, retry, executor);
    }

    // --- (a) the breaker opens, the fallback answers, the breaker recovers ----------------------

    @Test
    void theBreakerOpensAnswersFastAndRecoversThroughHalfOpen() {
        List<String> transitions = new CopyOnWriteArrayList<>();
        breaker.getEventPublisher().onStateTransition(e -> transitions.add(e.getStateTransition().name()));
        ResilientRosterGateway gateway = gateway();
        boolean[] healthy = {false};
        roster.on("/rosters/version", n -> healthy[0] ? Reply.ok("{\"version\": 121}") : Reply.status(500));

        // Two calls, each tried 3 times by the retry, are 6 failures: more than enough to open.
        assertThatThrownBy(gateway::currentVersion).isInstanceOf(UpstreamException.class);
        assertThatThrownBy(gateway::currentVersion).isInstanceOf(UpstreamException.class);
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.OPEN);
        int callsWhileClosed = roster.hits("/rosters/version");

        // Open: the fallback answers at once with a clear "degraded" error; roster-service is not called.
        assertThatThrownBy(gateway::currentVersion).isInstanceOf(DegradedException.class)
                .hasMessageContaining("circuit open").hasCauseInstanceOf(CallNotPermittedException.class);
        assertThat(roster.hits("/rosters/version")).isEqualTo(callsWhileClosed);

        // roster-service comes back; after the open wait the breaker lets trial calls through.
        healthy[0] = true;
        await().atMost(Duration.ofSeconds(5)).until(() -> breaker.getState() == CircuitBreaker.State.HALF_OPEN);
        assertThat(gateway.currentVersion()).isEqualTo(121);
        assertThat(gateway.currentVersion()).isEqualTo(121);
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.CLOSED);
        assertThat(transitions).containsExactly("CLOSED_TO_OPEN", "OPEN_TO_HALF_OPEN", "HALF_OPEN_TO_CLOSED");
    }

    // --- retries only where the call is idempotent ----------------------------------------------

    @Test
    void theVersionReadIsRetried() {
        roster.on("/rosters/version", n -> n == 1 ? Reply.status(503) : Reply.ok("{\"version\": 118}"));
        assertThat(gateway().currentVersion()).isEqualTo(118);
        assertThat(roster.hits("/rosters/version")).isEqualTo(2);
    }

    @Test
    void applyWithItsOptionIdIsRetriedBecauseRosterServiceDeduplicatesIt() {
        roster.on("/rosters/apply", n -> n == 1 ? Reply.status(502)
                : Reply.ok("{\"applied\": true, \"roster_version\": 119}"));
        assertThat(gateway().apply(COMMAND)).isEqualTo(new ApplyResponse.Applied(119));
        assertThat(roster.hits("/rosters/apply")).isEqualTo(2);
    }

    @Test
    void applyWithoutAnIdempotencyKeyIsNeverRetried() {
        roster.on("/rosters/apply", n -> Reply.status(502));
        ApplyCommand noKey = new ApplyCommand(" ", "sc-1", 118, "ops-anna", COMMAND.changes());
        assertThatThrownBy(() -> gateway().apply(noKey)).isInstanceOf(UpstreamException.class);
        assertThat(roster.hits("/rosters/apply")).isEqualTo(1);
    }

    @Test
    void businessAnswersAreNotFailures() {
        roster.on("/rosters/apply", n -> new Reply(409, "{\"applied\": false, \"current_version\": 120}", 0));
        assertThat(gateway().apply(COMMAND)).isEqualTo(new ApplyResponse.VersionMoved(120));
        assertThat(roster.hits("/rosters/apply")).isEqualTo(1);
        assertThat(breaker.getMetrics().getNumberOfFailedCalls()).isZero();
    }

    @Test
    void aPlanTheRosterCannotReadIsAnAnswerToo() {
        roster.on("/rosters/apply", n -> new Reply(400, "{\"status\": 400, \"detail\": \"C-041 does not hold pairing P-0412\"}", 0));
        assertThat(gateway().apply(COMMAND)).isEqualTo(new ApplyResponse.InvalidPlan("C-041 does not hold pairing P-0412"));
        assertThat(roster.hits("/rosters/apply")).isEqualTo(1);
        assertThat(breaker.getMetrics().getNumberOfFailedCalls()).isZero();
    }

    // --- time limit -----------------------------------------------------------------------------

    @Test
    void aSlowRosterServiceIsCutOffByTheTimeLimiter() {
        roster.on("/rosters/version", n -> new Reply(200, "{\"version\": 1}", 2_000));
        ResilientRosterGateway gateway = new ResilientRosterGateway(
                new HttpRosterGateway(RestClient.builder(), roster.url(), "tok"), breaker, bulkhead, timeLimiter,
                Retry.of("no-retry", RetryConfig.custom().maxAttempts(1).build()), executor);
        long start = System.nanoTime();
        assertThatThrownBy(gateway::currentVersion).isInstanceOf(UpstreamException.class)
                .hasMessageContaining("did not answer in time");
        assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofMillis(1_800));
        assertThat(breaker.getMetrics().getNumberOfFailedCalls()).isEqualTo(1);
    }

    // --- (d) the bulkhead rejects when full -----------------------------------------------------

    @Test
    void theBulkheadRejectsACallWhenAllPlacesAreTaken() throws Exception {
        CountDownLatch inside = new CountDownLatch(2);
        CountDownLatch release = new CountDownLatch(1);
        RosterGateway slow = new RosterGateway() {
            @Override
            public long currentVersion() {
                inside.countDown();
                try {
                    release.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
                return 7;
            }

            @Override
            public ApplyResponse apply(ApplyCommand command) {
                throw new UnsupportedOperationException();
            }
        };
        ResilientRosterGateway gateway = new ResilientRosterGateway(slow, breaker, bulkhead,
                TimeLimiter.of(Duration.ofSeconds(10)), retry, executor);
        try (ExecutorService callers = Executors.newVirtualThreadPerTaskExecutor()) {
            Future<Long> first = callers.submit(gateway::currentVersion);
            Future<Long> second = callers.submit(gateway::currentVersion);
            assertThat(inside.await(5, TimeUnit.SECONDS)).isTrue();
            assertThat(bulkhead.getMetrics().getAvailableConcurrentCalls()).isZero();

            assertThatThrownBy(gateway::currentVersion).isInstanceOf(DegradedException.class)
                    .hasMessageContaining("busy").hasCauseInstanceOf(BulkheadFullException.class);

            release.countDown();
            assertThat(first.get(5, TimeUnit.SECONDS)).isEqualTo(7);
            assertThat(second.get(5, TimeUnit.SECONDS)).isEqualTo(7);
        }
        assertThat(gateway.currentVersion()).isEqualTo(7);
        assertThat(breaker.getMetrics().getNumberOfFailedCalls()).as("a full bulkhead does not count against the breaker")
                .isZero();
    }

    @Test
    void otherFailuresAreUpstreamErrors() {
        RosterGateway broken = new RosterGateway() {
            @Override
            public long currentVersion() {
                throw new IllegalStateException("bug");
            }

            @Override
            public ApplyResponse apply(ApplyCommand command) {
                throw new IllegalStateException("bug");
            }
        };
        assertThatThrownBy(() -> gateway(broken).currentVersion()).isInstanceOf(UpstreamException.class)
                .hasRootCauseMessage("bug");
    }

    @Test
    void anInterruptedCallerKeepsItsInterruptFlag() {
        roster.on("/rosters/version", n -> new Reply(200, "{\"version\": 1}", 1_000));
        Thread.currentThread().interrupt();
        try {
            assertThatThrownBy(() -> gateway().currentVersion()).isInstanceOf(UpstreamException.class);
            assertThat(Thread.currentThread().isInterrupted()).isTrue();
        } finally {
            Thread.interrupted();
        }
    }

    private static RosterStandIn newStandIn() {
        try {
            return new RosterStandIn();
        } catch (java.io.IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
