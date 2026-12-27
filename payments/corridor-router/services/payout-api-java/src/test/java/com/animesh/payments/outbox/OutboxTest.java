// Author: Animesh Kumar Dubey
package com.animesh.payments.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.payments.outbox.OutboxEvent.Channel;
import com.animesh.payments.outbox.OutboxEvent.Status;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

class OutboxTest {
    private static final Instant NOW = Instant.parse("2026-12-20T06:00:00Z");
    private final OutboxRepository repository = mock(OutboxRepository.class);
    private final ChannelSender sender = mock(ChannelSender.class);
    private final OutboxProperties defaults = new OutboxProperties(0, null, null);
    private OutboxRelay relay;

    private static OutboxEvent event(Channel channel) {
        return new OutboxEvent(UUID.randomUUID(), UUID.randomUUID(), "m", channel, "topic", "key", "type", "{}", NOW);
    }

    @BeforeEach
    void setUp() {
        when(sender.channel()).thenReturn(Channel.WEBHOOK);
        when(sender.firstWait()).thenReturn(Duration.ofSeconds(5));
        when(sender.maxAttempts()).thenReturn(3);
        relay = new OutboxRelay(repository, List.of(sender),
                new TransactionTemplate(mock(PlatformTransactionManager.class)), defaults,
                Clock.fixed(NOW, ZoneOffset.UTC));
    }

    private OutboxEvent due() {
        OutboxEvent event = event(Channel.WEBHOOK);
        when(repository.lockDue(eq("WEBHOOK"), any(), anyInt())).thenReturn(List.of(event.getId()));
        when(repository.findAllById(any())).thenReturn(List.of(event));
        return event;
    }

    @Test
    void waitsLongerAfterEveryFailureAndThenGivesUp() throws Exception {
        OutboxEvent event = due();
        doThrow(new IllegalStateException("x".repeat(600))).when(sender).send(any());
        assertThat(relay.relayDue(Channel.WEBHOOK)).isEqualTo(1);
        verify(repository).claim(List.of(event.getId()), NOW.plusSeconds(60));
        assertThat(event.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(5));
        assertThat(event.getLastError()).hasSize(500);
        relay.relayDue(Channel.WEBHOOK);
        assertThat(event.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(10));
        doThrow(new IllegalStateException()).when(sender).send(any());
        relay.relayDue(Channel.WEBHOOK);
        assertThat(event.getStatus()).isEqualTo(Status.FAILED);
        assertThat(event.getLastError()).isEqualTo("IllegalStateException");
        assertThat(event.getAttempts()).isEqualTo(3);
        relay.close();
    }

    @Test
    void aPausedReceiverCostsNoTry() throws Exception {
        OutboxEvent event = due();
        doThrow(new ChannelSender.PostponedException("paused", Duration.ofSeconds(60))).when(sender).send(any());
        relay.relayDue(Channel.WEBHOOK);
        assertThat(event.getAttempts()).isZero();
        assertThat(event.getStatus()).isEqualTo(Status.PENDING);
        assertThat(event.getNextAttemptAt()).isEqualTo(NOW.plusSeconds(60));
    }

    @Test
    void aResultThatCannotBeSavedLeavesTheClaimToRunOut() {
        due();
        when(repository.save(any())).thenThrow(new IllegalStateException("database down"));
        assertThat(relay.relayDue(Channel.WEBHOOK)).isEqualTo(1);
    }

    @Test
    void anInterruptedRelayStopsWaiting() throws Exception {
        due();
        CountDownLatch never = new CountDownLatch(1);
        org.mockito.Mockito.doAnswer(call -> never.await(5, java.util.concurrent.TimeUnit.SECONDS))
                .when(sender).send(any());
        Thread.currentThread().interrupt();
        relay.relayDue(Channel.WEBHOOK);
        assertThat(Thread.interrupted()).isTrue();
        never.countDown();
    }

    @Test
    void kafkaEventsAreNeverGivenUpOn() {
        OutboxEvent event = event(Channel.KAFKA);
        for (int i = 0; i < 100; i++) {
            event.failed("broker down", NOW, Duration.ofSeconds(2), 0);
        }
        assertThat(event.getStatus()).isEqualTo(Status.PENDING);
        assertThat(event.getNextAttemptAt()).as("the wait is capped").isEqualTo(NOW.plus(Duration.ofMinutes(5)));
    }

    @Test
    @SuppressWarnings("unchecked")
    void kafkaSenderWaitsForTheBroker() throws Exception {
        KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
        KafkaSender kafkaSender = new KafkaSender(kafka);
        when(kafka.send("topic", "key", "{}")).thenReturn(CompletableFuture.completedFuture(null));
        kafkaSender.send(event(Channel.KAFKA));
        when(kafka.send("topic", "key", "{}"))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("no broker")));
        assertThatThrownBy(() -> kafkaSender.send(event(Channel.KAFKA))).hasRootCauseMessage("no broker");
        assertThat(kafkaSender.maxAttempts()).isZero();
        assertThat(kafkaSender.firstWait()).isEqualTo(Duration.ofSeconds(2));
        assertThat(kafkaSender.channel()).isEqualTo(Channel.KAFKA);
    }

    @Test
    void schedulerDrainsTheOutboxAndCleansUp() {
        OutboxRelay busy = mock(OutboxRelay.class);
        when(busy.relayDue(Channel.WEBHOOK)).thenReturn(50, 3, 0);
        OutboxScheduler scheduler = new OutboxScheduler(busy);
        scheduler.relayWebhooks();
        verify(busy, org.mockito.Mockito.times(3)).relayDue(Channel.WEBHOOK);
        verify(busy, org.mockito.Mockito.never()).relayDue(Channel.KAFKA);
        scheduler.relayEvents();
        verify(busy).relayDue(Channel.KAFKA);
        scheduler.cleanUp();
        verify(busy).cleanUp();
        assertThat(defaults.keepSentFor()).isEqualTo(Duration.ofDays(7));
        assertThat(defaults.batch()).isEqualTo(50);
    }
}
