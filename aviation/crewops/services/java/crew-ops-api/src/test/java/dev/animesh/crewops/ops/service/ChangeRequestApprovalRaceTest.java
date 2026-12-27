// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Instant;
import java.time.ZoneOffset;
import java.util.Optional;
import java.util.Set;

import org.junit.jupiter.api.Test;

import dev.animesh.crewops.ops.domain.ChangeRequest;
import dev.animesh.crewops.ops.domain.ChangeRequestKind;
import dev.animesh.crewops.ops.domain.ConflictException;
import dev.animesh.crewops.ops.repo.ChangeRequestRepository;
import dev.animesh.crewops.ops.repo.RuleSetRepository;

/**
 * Two owners approve the same pending request at once: the repository's conditional update lets only
 * one through, and the loser gets 409 without publishing, promoting or auditing anything.
 */
class ChangeRequestApprovalRaceTest {

    private static final Instant NOW = Instant.parse("2026-03-02T12:00:00Z");

    private final ChangeRequestRepository repo = mock(ChangeRequestRepository.class);
    private final RecoveryRequestPublisher publisher = mock(RecoveryRequestPublisher.class);
    private final ModelPromotionRelay promotions = mock(ModelPromotionRelay.class);
    private final RuleSetRepository ruleSets = mock(RuleSetRepository.class);
    private final AuditLog audit = mock(AuditLog.class);
    private final ChangeRequestService service =
            new ChangeRequestService(repo, publisher, promotions, ruleSets, audit, Clock.fixed(NOW, ZoneOffset.UTC));

    @Test
    void theSecondApproverOfARuleSetLosesWithAConflict() {
        when(repo.find("cr-1")).thenReturn(Optional.of(new ChangeRequest("cr-1", ChangeRequestKind.RULE_SET,
                "faa-part117-simplified:2", "rules-ravi", null, "PENDING", NOW)));
        when(repo.approve("cr-1", "rules-meera")).thenReturn(false);

        assertThatThrownBy(() -> service.approve("cr-1", "rules-meera", Set.of("rules-owner")))
                .isInstanceOf(ConflictException.class)
                .hasMessage("cr-1 was approved by someone else");

        verify(publisher, never()).rulesChanged(anyString(), anyInt(), anyString());
        verify(audit, never()).append(anyString(), anyString(), anyString(), any());
    }

    @Test
    void theSecondApproverOfAModelPromotionLosesWithAConflict() {
        when(repo.find("cr-2")).thenReturn(Optional.of(new ChangeRequest("cr-2", ChangeRequestKind.MODEL_PROMOTION,
                "delay-forecaster:7", "ml-asha", null, "PENDING", NOW)));
        when(repo.approve("cr-2", "ml-dev")).thenReturn(false);

        assertThatThrownBy(() -> service.approve("cr-2", "ml-dev", Set.of("ml-owner")))
                .isInstanceOf(ConflictException.class);

        verify(promotions, never()).queue(anyString(), anyString(), anyString(), anyString());
        verify(audit, never()).append(anyString(), anyString(), anyString(), any());
    }
}
