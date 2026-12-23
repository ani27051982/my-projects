// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.routing.PolicyClient.NoRouteException;
import com.animesh.payments.routing.PolicyClient.PolicyDecision;
import com.animesh.payments.routing.PolicyClient.Reason;
import com.animesh.payments.routing.PolicyClient.RouteRequest;
import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import java.util.Optional;
import java.util.function.Supplier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClientException;

/**
 * A circuit breaker and a bulkhead around the route policy. While the policy is down a payout no
 * longer waits for it: the answer is empty at once and routing falls back to the static rule.
 */
@Component
public class PolicyGuard {
    private static final Logger LOG = LoggerFactory.getLogger(PolicyGuard.class);
    private final PolicyClient policy;
    private final CircuitBreaker breaker;
    private final Bulkhead bulkhead;

    public PolicyGuard(PolicyClient policy, CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads,
            CorridorProperties properties) {
        this.policy = policy;
        this.breaker = breakers.circuitBreaker("route-policy", CircuitBreakerConfig.custom()
                .slidingWindowSize(20).minimumNumberOfCalls(20).failureRateThreshold(50)
                .waitDurationInOpenState(properties.policy().pauseFor())
                .permittedNumberOfCallsInHalfOpenState(3)
                .ignoreExceptions(NoRouteException.class, BulkheadFullException.class).build());
        this.bulkhead = bulkheads.bulkhead("route-policy", BulkheadConfig.custom()
                .maxConcurrentCalls(properties.policy().maxConcurrent()).maxWaitDuration(Duration.ZERO).build());
    }

    /**
     * The policy's choice, or empty when it did not answer.
     *
     * @throws NoRouteException when the policy answered that no allowed route is left
     */
    public Optional<PolicyDecision> choose(RouteRequest request) {
        return call("choose a route", () -> policy.choose(request));
    }

    /** Reports what happened on a route; empty when there is no reason or the policy did not answer. */
    public Optional<Reason> reportOutcome(String routeId, boolean success, long latencyMs, String reasonText) {
        return call("report an outcome", () -> policy.reportOutcome(routeId, success, latencyMs, reasonText));
    }

    private <T> Optional<T> call(String what, Supplier<T> request) {
        try {
            return Optional.ofNullable(breaker.executeSupplier(() -> bulkhead.executeSupplier(request)));
        } catch (CallNotPermittedException | BulkheadFullException paused) {
            return Optional.empty();
        } catch (RestClientException error) {
            LOG.warn("Route policy could not {}: {}", what, error.getMessage());
            return Optional.empty();
        }
    }
}
