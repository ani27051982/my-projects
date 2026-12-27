// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

import org.junit.jupiter.api.Test;

import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.notify.channel.Channel;
import dev.animesh.crewops.notify.channel.ChannelUnavailableException;
import dev.animesh.crewops.notify.channel.DeliveryException;
import dev.animesh.crewops.notify.channel.ResilientChannel;
import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageStatus;
import dev.animesh.crewops.notify.store.MessageStore;

/** Outbound sends behind a breaker and a bulkhead; protected sends are deferred, never lost. */
class ResilientDeliveryTest {

    private static final Instant NOW = Instant.parse("2026-03-03T08:00:00Z");
    private static final CrewMessage MESSAGE = CrewMessage.pending("m-1", "C-041", "opt-1", 119, "hi", NOW);

    private final CircuitBreaker breaker = CircuitBreaker.of("crew-channel", CircuitBreakerConfig.custom()
            .slidingWindowSize(3).minimumNumberOfCalls(3).failureRateThreshold(50)
            .waitDurationInOpenState(Duration.ofMinutes(1))
            .ignoreExceptions(DeliveryException.class, BulkheadFullException.class).build());
    private final Bulkhead bulkhead = Bulkhead.of("crew-channel", BulkheadConfig.custom()
            .maxConcurrentCalls(1).maxWaitDuration(Duration.ZERO).build());

    /** A provider that is down, with a counter of how often it was called. */
    private static final class DownProvider implements Channel {
        final AtomicInteger calls = new AtomicInteger();

        @Override
        public String name() {
            return "sandbox";
        }

        @Override
        public void deliver(CrewMessage message) {
            calls.incrementAndGet();
            throw new IllegalStateException("provider unreachable");
        }
    }

    @Test
    void aDownProviderOpensTheBreakerAndLaterSendsAreNotTried() {
        DownProvider provider = new DownProvider();
        ResilientChannel channel = new ResilientChannel(provider, breaker, bulkhead);
        for (int i = 0; i < 3; i++) {
            assertThatThrownBy(() -> channel.deliver(MESSAGE)).isInstanceOf(IllegalStateException.class);
        }
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.OPEN);
        assertThatThrownBy(() -> channel.deliver(MESSAGE)).isInstanceOf(ChannelUnavailableException.class)
                .hasCauseInstanceOf(CallNotPermittedException.class);
        assertThat(provider.calls).hasValue(3);
        assertThat(channel.name()).isEqualTo("sandbox");
    }

    @Test
    void anUnreachableCrewMemberDoesNotOpenTheBreaker() {
        Channel unreachable = new Channel() {
            @Override
            public String name() {
                return "sandbox";
            }

            @Override
            public void deliver(CrewMessage message) throws DeliveryException {
                throw new DeliveryException("no such number");
            }
        };
        ResilientChannel channel = new ResilientChannel(unreachable, breaker, bulkhead);
        for (int i = 0; i < 5; i++) {
            assertThatThrownBy(() -> channel.deliver(MESSAGE)).isExactlyInstanceOf(DeliveryException.class);
        }
        assertThat(breaker.getState()).isEqualTo(CircuitBreaker.State.CLOSED);
    }

    @Test
    void theBulkheadRejectsASendWhenAllPlacesAreTaken() throws Exception {
        CountDownLatch inside = new CountDownLatch(1);
        CountDownLatch release = new CountDownLatch(1);
        Channel slow = new Channel() {
            @Override
            public String name() {
                return "sandbox";
            }

            @Override
            public void deliver(CrewMessage message) {
                inside.countDown();
                try {
                    release.await(5, TimeUnit.SECONDS);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        };
        ResilientChannel channel = new ResilientChannel(slow, breaker, bulkhead);
        try (ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor()) {
            Future<?> first = pool.submit(() -> {
                channel.deliver(MESSAGE);
                return null;
            });
            assertThat(inside.await(5, TimeUnit.SECONDS)).isTrue();
            assertThatThrownBy(() -> channel.deliver(MESSAGE)).isInstanceOf(ChannelUnavailableException.class)
                    .hasMessageContaining("busy").hasCauseInstanceOf(BulkheadFullException.class);
            release.countDown();
            first.get(5, TimeUnit.SECONDS);
        }
        channel.deliver(MESSAGE);
        assertThat(breaker.getMetrics().getNumberOfFailedCalls()).isZero();
    }

    @Test
    void aCheckedFailureFromTheProviderIsReportedAsUnavailable() {
        Channel weird = new Channel() {
            @Override
            public String name() {
                return "sandbox";
            }

            @Override
            public void deliver(CrewMessage message) throws DeliveryException {
                sneaky(new java.io.IOException("socket closed"));
            }
        };
        assertThatThrownBy(() -> new ResilientChannel(weird, breaker, bulkhead).deliver(MESSAGE))
                .isInstanceOf(ChannelUnavailableException.class).hasMessageContaining("socket closed");
    }

    @Test
    void theRelayDefersAProtectedSendWithoutUsingATry() throws Exception {
        MessageStore store = mock(MessageStore.class);
        CrewMessage fifthTry = new CrewMessage(null, "m-1", "C-041", "opt-1", 119, "hi", "sandbox",
                MessageStatus.PENDING, 5, NOW, NOW, null, null, false);
        when(store.claimDue(any(), any())).thenReturn(Optional.of(fifthTry), Optional.empty());
        Channel open = mock(Channel.class);
        org.mockito.Mockito.doThrow(new ChannelUnavailableException("open", null)).when(open).deliver(any());
        NotifyProperties props = new NotifyProperties("t", true, new NotifyProperties.Relay(true, 10, 6,
                Duration.ofSeconds(5), Duration.ofMinutes(1), Duration.ofSeconds(60)), Duration.ofMinutes(30),
                new NotifyProperties.Sandbox(List.of()), null);
        SimpleMeterRegistry meters = new SimpleMeterRegistry();

        new OutboxRelay(store, open, props, Clock.fixed(NOW, ZoneOffset.UTC), meters).relay();

        verify(store).markFailed(eq("m-1"), eq(5), eq(MessageStatus.PENDING), eq(NOW.plusSeconds(5)));
        verify(store, never()).markFailed(any(), eq(6), eq(MessageStatus.UNDELIVERED), any());
        assertThat(meters.counter("crewops.notify.delivery", "result", "deferred").count()).isEqualTo(1);
    }

    @SuppressWarnings("unchecked")
    private static <E extends Throwable> void sneaky(Throwable e) throws E {
        throw (E) e;
    }
}
