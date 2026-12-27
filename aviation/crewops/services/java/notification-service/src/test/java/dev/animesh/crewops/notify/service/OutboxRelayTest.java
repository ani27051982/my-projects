// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.Test;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.notify.channel.Channel;
import dev.animesh.crewops.notify.config.NotifyProperties;
import dev.animesh.crewops.notify.store.MessageStore;

class OutboxRelayTest {

    private static NotifyProperties props(boolean enabled) {
        return new NotifyProperties("t", true, new NotifyProperties.Relay(enabled, 10, 6, Duration.ofSeconds(5),
                Duration.ofMinutes(1), Duration.ofSeconds(60)), Duration.ofMinutes(30),
                new NotifyProperties.Sandbox(List.of()), null);
    }

    @Test
    void backoffDoublesAndIsCapped() {
        OutboxRelay relay = new OutboxRelay(mock(MessageStore.class), mock(Channel.class), props(true),
                Clock.systemUTC(), new SimpleMeterRegistry());
        assertThat(relay.backoff(1)).isEqualTo(Duration.ofSeconds(5));
        assertThat(relay.backoff(2)).isEqualTo(Duration.ofSeconds(10));
        assertThat(relay.backoff(4)).isEqualTo(Duration.ofSeconds(40));
        assertThat(relay.backoff(5)).isEqualTo(Duration.ofMinutes(1));
        assertThat(relay.backoff(60)).isEqualTo(Duration.ofMinutes(1));
    }

    @Test
    void pollHonoursTheSwitch() {
        MessageStore store = mock(MessageStore.class);
        when(store.claimDue(any(), any())).thenReturn(Optional.empty());
        new OutboxRelay(store, mock(Channel.class), props(false), Clock.systemUTC(), new SimpleMeterRegistry()).poll();
        verify(store, never()).claimDue(any(), any());
        new OutboxRelay(store, mock(Channel.class), props(true), Clock.systemUTC(), new SimpleMeterRegistry()).poll();
        verify(store).claimDue(any(), any());
    }
}
