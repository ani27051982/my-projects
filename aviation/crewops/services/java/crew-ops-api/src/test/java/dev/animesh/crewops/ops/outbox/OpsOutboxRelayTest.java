// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.transaction.support.TransactionCallback;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.simple.SimpleMeterRegistry;

import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.repo.OutboxRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository.OutboxRow;
import dev.animesh.crewops.ops.service.EventSink;

class OpsOutboxRelayTest {

    private final OutboxRepository repo = mock(OutboxRepository.class);
    private final TransactionTemplate tx = new TransactionTemplate() {
        @Override
        public <T> T execute(TransactionCallback<T> action) {
            return action.doInTransaction(null);
        }
    };

    @Test
    void aFailedSendStopsTheBatchSoOrderIsKept() {
        when(repo.unsentEvents(anyInt())).thenReturn(List.of(new OutboxRow(1, "t", "k", "{\"n\":1}"),
                new OutboxRow(2, "t", "k", "{\"n\":2}"), new OutboxRow(3, "t", "k", "{\"n\":3}")));
        List<String> sent = new ArrayList<>();
        EventSink kafka = (topic, key, payload) -> {
            if (payload.contains("2")) {
                throw new UpstreamException("broker down");
            }
            sent.add(payload);
        };
        when(repo.lockRelay("kafka")).thenReturn(true);
        OpsOutboxRelay relay = new OpsOutboxRelay(repo, kafka, tx, new OutboxProperties(true, 10, Duration.ofSeconds(1)),
                new SimpleMeterRegistry());
        assertThat(relay.relay()).isEqualTo(1);
        assertThat(sent).containsExactly("{\"n\":1}");
        verify(repo).markSent(1);
        verify(repo, never()).markSent(2);
        verify(repo, never()).markSent(3);
    }

    @Test
    void pollHonoursTheSwitchAndLeavesTheTableToTheReplicaThatIsSending() {
        OpsOutboxRelay off = new OpsOutboxRelay(repo, (t, k, p) -> { }, tx,
                new OutboxProperties(false, 10, Duration.ofSeconds(1)), new SimpleMeterRegistry());
        off.poll();
        verify(repo, never()).unsentEvents(anyInt());
        OpsOutboxRelay on = new OpsOutboxRelay(repo, (t, k, p) -> { }, tx,
                new OutboxProperties(true, 10, Duration.ofSeconds(1)), new SimpleMeterRegistry());
        on.poll();
        verify(repo, never()).unsentEvents(anyInt());
        when(repo.lockRelay("kafka")).thenReturn(true);
        on.poll();
        verify(repo).unsentEvents(10);
        verify(repo, never()).markSent(anyLong());
    }
}
