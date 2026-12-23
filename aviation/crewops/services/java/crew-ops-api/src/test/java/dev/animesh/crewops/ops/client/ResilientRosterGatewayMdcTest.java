// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.slf4j.MDC;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.timelimiter.TimeLimiter;
import io.github.resilience4j.timelimiter.TimeLimiterConfig;

/**
 * On a pooled thread that already carries its own MDC, the call sees the caller's correlation id and
 * the thread gets its own MDC back afterwards, so one request's ids never leak into the next task.
 */
class ResilientRosterGatewayMdcTest {

    private final ExecutorService pool = Executors.newSingleThreadExecutor();

    @AfterEach
    void tearDown() {
        pool.shutdownNow();
        MDC.clear();
    }

    @Test
    void theCallerMdcIsUsedForTheCallAndThePooledThreadsOwnMdcIsRestored() throws Exception {
        pool.submit(() -> MDC.put("worker", "roster-pool-1")).get();

        AtomicReference<Map<String, String>> seenByCall = new AtomicReference<>();
        RosterGateway delegate = new RosterGateway() {
            @Override
            public long currentVersion() {
                seenByCall.set(MDC.getCopyOfContextMap());
                return 121;
            }

            @Override
            public ApplyResponse apply(ApplyCommand command) {
                throw new UnsupportedOperationException();
            }
        };
        ResilientRosterGateway gateway = new ResilientRosterGateway(delegate, CircuitBreaker.ofDefaults("roster"),
                Bulkhead.ofDefaults("roster"),
                TimeLimiter.of(TimeLimiterConfig.custom().timeoutDuration(Duration.ofSeconds(5)).build()),
                Retry.ofDefaults("roster"), pool);

        MDC.put("correlation_id", "corr-42");
        assertThat(gateway.currentVersion()).isEqualTo(121);

        assertThat(seenByCall.get()).containsEntry("correlation_id", "corr-42").doesNotContainKey("worker");
        assertThat(pool.submit(MDC::getCopyOfContextMap).get())
                .as("the pooled thread's own MDC is back")
                .isEqualTo(Map.of("worker", "roster-pool-1"));
    }
}
