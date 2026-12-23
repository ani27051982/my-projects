// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.channel;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.core.functions.CheckedRunnable;

import dev.animesh.crewops.notify.domain.CrewMessage;

/**
 * Sends through the delegate as CircuitBreaker ( Bulkhead ( deliver ) ). The bulkhead caps how many
 * sends are in flight to the provider at once; the breaker stops calling a provider that is down.
 * Neither drops a message: both answer ChannelUnavailableException and the relay tries again later.
 */
public class ResilientChannel implements Channel {

    private final Channel delegate;
    private final CircuitBreaker breaker;
    private final Bulkhead bulkhead;

    public ResilientChannel(Channel delegate, CircuitBreaker breaker, Bulkhead bulkhead) {
        this.delegate = delegate;
        this.breaker = breaker;
        this.bulkhead = bulkhead;
    }

    @Override
    public String name() {
        return delegate.name();
    }

    @Override
    public void deliver(CrewMessage message) throws DeliveryException {
        CheckedRunnable send = CircuitBreaker.decorateCheckedRunnable(breaker,
                Bulkhead.decorateCheckedRunnable(bulkhead, () -> delegate.deliver(message)));
        try {
            send.run();
        } catch (CallNotPermittedException e) {
            throw new ChannelUnavailableException(delegate.name() + " channel circuit is open", e);
        } catch (BulkheadFullException e) {
            throw new ChannelUnavailableException(delegate.name() + " channel is busy", e);
        } catch (DeliveryException | RuntimeException e) {
            throw e;
        } catch (Throwable e) {
            throw new ChannelUnavailableException(delegate.name() + " channel failed: " + e.getMessage(), e);
        }
    }
}
