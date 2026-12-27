// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;

import org.junit.jupiter.api.Test;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.support.SendResult;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.roster.config.RosterProperties;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.repo.RosterRepository.OutboxRow;

class OutboxRelayTest {

    @SuppressWarnings("unchecked")
    private final KafkaTemplate<String, String> kafka = mock(KafkaTemplate.class);
    private final RosterRepository repo = mock(RosterRepository.class);
    private final SimpleMeterRegistry meters = new SimpleMeterRegistry();

    private OutboxRelay relay(boolean enabled) {
        when(repo.lockRelay()).thenReturn(true);
        PlatformTransactionManager ptm = mock(PlatformTransactionManager.class);
        when(ptm.getTransaction(any())).thenReturn(mock(TransactionStatus.class));
        var props = new RosterProperties("t", false, Duration.ofHours(24), null,
                new RosterProperties.Outbox(enabled, 10, Duration.ofMillis(200)));
        return new OutboxRelay(repo, kafka, new TransactionTemplate(ptm), props, meters);
    }

    @Test
    void aFailedSendStopsTheBatchAndLeavesTheRowUnsent() {
        when(repo.unsent(anyInt())).thenReturn(List.of(new OutboxRow(1, "t", "k", "{}"), new OutboxRow(2, "t", "k", "{}")));
        when(kafka.send("t", "k", "{}")).thenReturn(CompletableFuture.failedFuture(new IllegalStateException("down")));

        assertThat(relay(true).relay()).isZero();

        verify(repo, never()).markSent(1);
        assertThat(meters.counter("crewops.outbox.failed").count()).isEqualTo(1);
    }

    @Test
    void aSendThatNeverCompletesTimesOut() {
        when(repo.unsent(anyInt())).thenReturn(List.of(new OutboxRow(1, "t", "k", "{}")));
        when(kafka.send("t", "k", "{}")).thenReturn(new CompletableFuture<SendResult<String, String>>());

        assertThat(relay(true).relay()).isZero();
        verify(repo, never()).markSent(1);
    }

    @Test
    void anInterruptedSendRestoresTheFlag() {
        when(repo.unsent(anyInt())).thenReturn(List.of(new OutboxRow(1, "t", "k", "{}")));
        when(kafka.send("t", "k", "{}")).thenReturn(new CompletableFuture<SendResult<String, String>>());
        Thread.currentThread().interrupt();
        try {
            assertThat(relay(true).relay()).isZero();
            assertThat(Thread.currentThread().isInterrupted()).isTrue();
        } finally {
            Thread.interrupted();
        }
    }

    @Test
    void successfulSendsAreMarkedAndPollHonoursTheSwitch() {
        when(repo.unsent(anyInt())).thenReturn(List.of(new OutboxRow(5, "t", "k", "{}")));
        when(kafka.send("t", "k", "{}")).thenReturn(CompletableFuture.completedFuture(null));

        relay(false).poll();
        verify(repo, never()).unsent(anyInt());

        relay(true).poll();
        verify(repo).markSent(5);
        assertThat(meters.counter("crewops.outbox.sent").count()).isEqualTo(1);
    }

    @Test
    void pollSurvivesADatabaseOutageAndSendsOnceItIsBack() {
        when(repo.unsent(anyInt()))
                .thenThrow(new DataAccessResourceFailureException("connection refused"))
                .thenReturn(List.of(new OutboxRow(7, "t", "k", "{}")));
        when(kafka.send("t", "k", "{}")).thenReturn(CompletableFuture.completedFuture(null));
        OutboxRelay relay = relay(true);

        relay.poll();
        verify(repo, never()).markSent(7);
        verify(kafka, never()).send("t", "k", "{}");

        relay.poll();
        verify(repo).markSent(7);
        assertThat(meters.counter("crewops.outbox.sent").count()).isEqualTo(1);
    }

    @Test
    void pollSurvivesATransactionThatCannotStart() {
        PlatformTransactionManager ptm = mock(PlatformTransactionManager.class);
        when(ptm.getTransaction(any())).thenThrow(new CannotCreateTransactionException("pool exhausted"));
        var props = new RosterProperties("t", false, Duration.ofHours(24), null,
                new RosterProperties.Outbox(true, 10, Duration.ofMillis(200)));
        OutboxRelay relay = new OutboxRelay(repo, kafka, new TransactionTemplate(ptm), props, meters);

        relay.poll();

        verify(repo, never()).unsent(anyInt());
        assertThat(meters.counter("crewops.outbox.sent").count()).isZero();
        assertThat(meters.counter("crewops.outbox.failed").count()).isZero();
    }
}
