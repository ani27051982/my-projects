// Author: Animesh Kumar Dubey
package com.animesh.payments.partner;

import com.animesh.payments.partner.PartnerResult.Status;
import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;

/**
 * Puts a time limit, a bulkhead and a circuit breaker around every partner, so one bad partner
 * cannot slow the others. A call that was refused here never left the service, so the payout may
 * try another route. A call that got no answer in time is unknown and must be checked first.
 */
public class GuardedPartnerAdapter implements PartnerAdapter, AutoCloseable {
    private static final Set<Status> BAD = Set.of(Status.SOFT_FAILED, Status.UNKNOWN);
    private final PartnerAdapter partners;
    private final CircuitBreakerRegistry breakers;
    private final BulkheadRegistry bulkheads;
    private final CircuitBreakerConfig breakerConfig;
    private final PartnerProperties settings;
    private final ExecutorService calls = Executors.newVirtualThreadPerTaskExecutor();

    public GuardedPartnerAdapter(PartnerAdapter partners, CircuitBreakerRegistry breakers,
            BulkheadRegistry bulkheads, PartnerProperties settings) {
        this.partners = partners;
        this.breakers = breakers;
        this.bulkheads = bulkheads;
        this.settings = settings;
        this.breakerConfig = CircuitBreakerConfig.custom()
                .slidingWindowSize(settings.breaker().window())
                .minimumNumberOfCalls(settings.breaker().minimumCalls())
                .failureRateThreshold(50)
                .waitDurationInOpenState(settings.breaker().openFor())
                .permittedNumberOfCallsInHalfOpenState(3)
                .automaticTransitionFromOpenToHalfOpenEnabled(true)
                .recordResult(result -> result instanceof PartnerResult answer && BAD.contains(answer.status()))
                .build();
    }

    /** False while the partner's breaker is open; routing then prefers other partners. */
    public boolean available(String partner) {
        return breaker(partner).getState() != CircuitBreaker.State.OPEN;
    }

    private CircuitBreaker breaker(String partner) {
        return breakers.circuitBreaker("partner-" + partner, breakerConfig);
    }

    private Bulkhead bulkhead(String name, int limit) {
        return bulkheads.bulkhead(name, BulkheadConfig.custom().maxConcurrentCalls(limit)
                .maxWaitDuration(Duration.ZERO).build());
    }

    @Override
    public PartnerResult send(String partner, Pacs008Message message) {
        Bulkhead bulkhead = bulkhead("partner-" + partner, settings.maxConcurrentSends());
        if (!bulkhead.tryAcquirePermission()) {
            return PartnerResult.notSent("Partner busy: too many payments in flight");
        }
        try {
            CircuitBreaker breaker = breaker(partner);
            if (!breaker.tryAcquirePermission()) {
                return PartnerResult.notSent("Partner paused after repeated failures");
            }
            long started = breaker.getCurrentTimestamp();
            PartnerResult result = limited(() -> partners.send(partner, message), settings.sendTimeout());
            breaker.onResult(breaker.getCurrentTimestamp() - started, breaker.getTimestampUnit(), result);
            return result;
        } finally {
            bulkhead.onComplete();
        }
    }

    /** Status requests are allowed while the breaker is open: they are how a payout gets unstuck. */
    @Override
    public PartnerResult status(String partner, String messageId) {
        return ask(partner, () -> partners.status(partner, messageId));
    }

    @Override
    public PartnerResult cancel(String partner, String messageId) {
        return ask(partner, () -> partners.cancel(partner, messageId));
    }

    private PartnerResult ask(String partner, Supplier<PartnerResult> request) {
        Bulkhead bulkhead = bulkhead("partner-status-" + partner, settings.maxConcurrentChecks());
        if (!bulkhead.tryAcquirePermission()) {
            return PartnerResult.unknown("Too many status requests in flight", 0);
        }
        try {
            return limited(request, settings.statusTimeout());
        } finally {
            bulkhead.onComplete();
        }
    }

    private PartnerResult limited(Supplier<PartnerResult> call, Duration limit) {
        Future<PartnerResult> answer = calls.submit(call::get);
        try {
            return answer.get(limit.toMillis(), TimeUnit.MILLISECONDS);
        } catch (TimeoutException late) {
            answer.cancel(true);
            return PartnerResult.unknown("No answer in " + limit.toMillis() + " ms", limit.toMillis());
        } catch (ExecutionException error) {
            // The connector broke at a point we cannot place, so the payment may have left.
            return PartnerResult.unknown("The partner call failed", 0);
        } catch (InterruptedException stopped) {
            answer.cancel(true);
            Thread.currentThread().interrupt();
            return PartnerResult.unknown("Stopped while waiting for the partner", 0);
        }
    }

    @Override
    public void close() {
        calls.shutdownNow();
    }
}
