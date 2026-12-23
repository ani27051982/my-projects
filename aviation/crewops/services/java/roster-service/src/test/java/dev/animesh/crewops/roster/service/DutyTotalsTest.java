// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Duration;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.core.StringRedisTemplate;

import dev.animesh.crewops.roster.config.RosterProperties;
import dev.animesh.crewops.roster.repo.RosterRepository;

class DutyTotalsTest {

    @Test
    void refreshFailuresAfterCommitAreSwallowed() {
        RosterRepository repo = mock(RosterRepository.class);
        when(repo.crewExists("C1")).thenThrow(new IllegalStateException("db gone"));
        var totals = new DutyTotals(repo, mock(DutyBuilder.class), mock(RuleSetProvider.class),
                mock(StringRedisTemplate.class), new RosterProperties("t", false, Duration.ofHours(24), null,
                new RosterProperties.Outbox(true, 1, Duration.ofSeconds(1))), Clock.systemUTC());

        assertThatCode(() -> totals.refreshQuietly(List.of("C1"))).doesNotThrowAnyException();
    }
}
