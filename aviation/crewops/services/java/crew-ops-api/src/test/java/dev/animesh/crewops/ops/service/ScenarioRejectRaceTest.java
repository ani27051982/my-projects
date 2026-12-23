// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

import dev.animesh.crewops.ops.client.RosterGateway;
import dev.animesh.crewops.ops.domain.DecisionOutcome;
import dev.animesh.crewops.ops.domain.RejectionResult;
import dev.animesh.crewops.ops.domain.Scenario;
import dev.animesh.crewops.ops.domain.ScenarioStatus;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.repo.DecisionRepository;
import dev.animesh.crewops.ops.repo.DecisionRepository.DecisionRow;
import dev.animesh.crewops.ops.repo.ScenarioRepository;

/**
 * Two rejections with the same Idempotency-Key race: both miss the key on the first look, the
 * database's unique key lets one insert through and the other rolls back and replays the winner's
 * answer, or refuses it when the key was used for a different reason.
 */
class ScenarioRejectRaceTest {

    private static final Instant NOW = Instant.parse("2026-03-02T12:00:00Z");

    private final ScenarioRepository scenarios = mock(ScenarioRepository.class);
    private final DecisionRepository decisions = mock(DecisionRepository.class);
    private final AuditLog audit = mock(AuditLog.class);
    private final ScenarioStream stream = mock(ScenarioStream.class);
    private final PlatformTransactionManager ptm = mock(PlatformTransactionManager.class);
    private final TransactionStatus txStatus = mock(TransactionStatus.class);
    private ScenarioService service;

    private static Scenario scenario(ScenarioStatus status) {
        return new Scenario("sc-1", "cl-ORD", List.of("r-1"), List.of("C-041"), status,
                NOW.plusSeconds(600), NOW, NOW, 118);
    }

    @BeforeEach
    void setUp() {
        when(ptm.getTransaction(any())).thenReturn(txStatus);
        service = new ScenarioService(scenarios, decisions, mock(RosterGateway.class),
                mock(RecoveryRequestPublisher.class), audit, stream, mock(StringRedisTemplate.class),
                new TransactionTemplate(ptm), null, Clock.fixed(NOW, ZoneOffset.UTC));
        when(scenarios.findForUpdate("sc-1")).thenReturn(Optional.of(scenario(ScenarioStatus.OPTIONS_READY)));
        doThrow(new DuplicateKeyException("decision_idempotency_key_key")).when(decisions).insert(any());
    }

    @Test
    void theLoserRollsBackAndReplaysTheWinnersRejection() {
        DecisionRow winner = new DecisionRow("dec-won", "sc-1", null, "ops-bob", "key-7",
                DecisionOutcome.REJECTED.name(), "{\"reason\":\"crew timed out\"}", "crew timed out");
        when(decisions.findByKey("key-7")).thenReturn(Optional.empty(), Optional.of(winner));
        when(scenarios.find("sc-1")).thenReturn(Optional.of(scenario(ScenarioStatus.REJECTED)));

        RejectionResult result = service.reject("sc-1", "  crew timed out ", "key-7", "ops-anna");

        assertThat(result.replayed()).isTrue();
        assertThat(result.decisionId()).isEqualTo("dec-won");
        assertThat(result.decidedBy()).isEqualTo("ops-bob");
        assertThat(result.reason()).isEqualTo("crew timed out");
        assertThat(result.status()).isEqualTo(ScenarioStatus.REJECTED);
        verify(ptm).rollback(txStatus);
        verify(ptm, never()).commit(any());
        verify(scenarios, never()).updateStatus(anyString(), any(), any());
        verify(audit, never()).append(anyString(), anyString(), anyString(), any());
        verify(stream, never()).publish(anyString(), any());
    }

    @Test
    void theLoserIsRefusedWhenTheWinnerUsedTheKeyForAnotherReason() {
        DecisionRow winner = new DecisionRow("dec-won", "sc-1", null, "ops-bob", "key-8",
                DecisionOutcome.REJECTED.name(), "{\"reason\":\"other\"}", "other");
        when(decisions.findByKey("key-8")).thenReturn(Optional.empty(), Optional.of(winner));

        assertThatThrownBy(() -> service.reject("sc-1", "crew timed out", "key-8", "ops-anna"))
                .isInstanceOf(UnprocessableException.class)
                .hasMessageContaining("key-8");
        verify(ptm).rollback(txStatus);
        verify(stream, never()).publish(anyString(), any());
    }
}
