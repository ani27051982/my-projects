// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.util.ArrayList;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.mockito.InOrder;
import org.springframework.transaction.CannotCreateTransactionException;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.repo.ChangeRequestRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository.OutboxRow;

class ModelPromotionRelayTest {

    private final OutboxRepository outbox = mock(OutboxRepository.class);
    private final ModelRegistry models = mock(ModelRegistry.class);
    private final AuditLog audit = mock(AuditLog.class);
    private final PlatformTransactionManager ptm = mock(PlatformTransactionManager.class);
    private final ModelPromotionRelay relay = new ModelPromotionRelay(outbox, models, mock(ChangeRequestRepository.class),
            audit, new TransactionTemplate(ptm));

    private static OutboxRow row(long id, String version) {
        return new OutboxRow(id, OutboxRepository.CHAMPION, "m", """
                {"requestId": "cr-%s", "model": "m", "version": "%s", "approvedBy": "ml-max"}""".formatted(version, version));
    }

    @Test
    void whileMlflowIsAwayNoLaterPromotionOvertakesAnEarlierOne() {
        when(outbox.lockRelay("mlflow")).thenReturn(true);
        when(outbox.unsentPromotions(anyInt())).thenReturn(List.of(row(1, "7"), row(2, "8")));
        doThrow(new UpstreamException("MLflow down")).when(models).promote("m", "7");
        relay.poll();
        verify(models, never()).promote("m", "8");
        verify(outbox, never()).markSent(anyLong());
        verify(audit, never()).append(anyString(), anyString(), anyString(), any());
    }

    /** The audit chain is locked from an append to the commit, so no call to MLflow may come between the two. */
    @Test
    void everyPromotionHasATransactionOfItsOwn() {
        when(outbox.lockRelay("mlflow")).thenReturn(true);
        List<OutboxRow> waiting = new ArrayList<>(List.of(row(1, "7"), row(2, "8")));
        when(outbox.unsentPromotions(anyInt()))
                .thenAnswer(call -> List.copyOf(waiting.subList(0, Math.min(waiting.size(), call.getArgument(0)))));
        doAnswer(call -> waiting.removeIf(r -> r.id() == call.<Long>getArgument(0))).when(outbox).markSent(anyLong());
        relay.poll();
        InOrder order = inOrder(models, audit, ptm);
        order.verify(models).promote("m", "7");
        order.verify(audit).append(anyString(), anyString(), eq("cr-7"), any());
        order.verify(ptm).commit(any());
        order.verify(models).promote("m", "8");
        order.verify(audit).append(anyString(), anyString(), eq("cr-8"), any());
        order.verify(ptm).commit(any());
    }

    @Test
    void anotherReplicaMayBeAtItAndTheDatabaseMayBeAway() {
        relay.poll();
        verify(outbox, never()).unsentPromotions(anyInt());
        when(ptm.getTransaction(any())).thenThrow(new CannotCreateTransactionException("pool exhausted"));
        relay.poll();
        verify(models, never()).promote(anyString(), anyString());
    }
}
