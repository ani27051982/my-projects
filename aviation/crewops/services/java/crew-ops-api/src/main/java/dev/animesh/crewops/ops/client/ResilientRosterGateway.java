// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.client;

import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.TimeoutException;
import java.util.function.Supplier;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.retry.Retry;
import io.github.resilience4j.timelimiter.TimeLimiter;

import dev.animesh.crewops.ops.domain.DegradedException;
import dev.animesh.crewops.ops.domain.UpstreamException;

/**
 * roster-service calls wrapped as Retry ( CircuitBreaker ( TimeLimiter ( Bulkhead ( call ) ) ) ).
 * <ul>
 *   <li>Bulkhead: at most N calls to roster-service at once, so a slow roster-service cannot take
 *       every request thread of crew-ops-api with it.</li>
 *   <li>TimeLimiter: a call that takes too long is abandoned and counted as a failure.</li>
 *   <li>CircuitBreaker: after enough failures calls fail fast (503) until roster-service recovers.</li>
 *   <li>Retry: only for idempotent calls. GET /rosters/version always; POST /rosters/apply only when it
 *       carries its idempotency key, the option id (roster-service returns the first result for a
 *       repeated option id, so a retry after a lost answer cannot apply a change twice).</li>
 * </ul>
 */
public class ResilientRosterGateway implements RosterGateway {

    private final RosterGateway delegate;
    private final CircuitBreaker breaker;
    private final Bulkhead bulkhead;
    private final TimeLimiter timeLimiter;
    private final Retry retry;
    private final ExecutorService executor;

    public ResilientRosterGateway(RosterGateway delegate, CircuitBreaker breaker, Bulkhead bulkhead,
                                  TimeLimiter timeLimiter, Retry retry, ExecutorService executor) {
        this.delegate = delegate;
        this.breaker = breaker;
        this.bulkhead = bulkhead;
        this.timeLimiter = timeLimiter;
        this.retry = retry;
        this.executor = executor;
    }

    @Override
    public long currentVersion() {
        return call(delegate::currentVersion, true);
    }

    @Override
    public ApplyResponse apply(ApplyCommand command) {
        boolean idempotent = command.optionId() != null && !command.optionId().isBlank();
        return call(() -> delegate.apply(command), idempotent);
    }

    private <T> T call(Supplier<T> supplier, boolean retryable) {
        Callable<T> timed = () -> timeLimiter.executeFutureSupplier(
                () -> executor.submit(() -> bulkhead.executeSupplier(supplier)));
        Callable<T> guarded = CircuitBreaker.decorateCallable(breaker, timed);
        if (retryable) {
            guarded = Retry.decorateCallable(retry, guarded);
        }
        try {
            return guarded.call();
        } catch (CallNotPermittedException e) {
            throw new DegradedException("roster-service is unavailable (circuit open); try again shortly", e);
        } catch (BulkheadFullException e) {
            throw new DegradedException("roster-service is busy (too many calls in flight); try again shortly", e);
        } catch (TimeoutException e) {
            throw new UpstreamException("roster-service did not answer in time", e);
        } catch (UpstreamException e) {
            throw e;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new UpstreamException("interrupted while calling roster-service", e);
        } catch (Exception e) {
            throw new UpstreamException("roster-service call failed", e);
        }
    }
}
