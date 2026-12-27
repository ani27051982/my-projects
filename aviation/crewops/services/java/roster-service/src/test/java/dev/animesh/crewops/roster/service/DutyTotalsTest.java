// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatCode;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.time.Clock;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.Test;
import org.springframework.data.redis.RedisConnectionFailureException;
import org.springframework.data.redis.core.StringRedisTemplate;

import dev.animesh.crewops.common.guard.LegalityGuard;
import dev.animesh.crewops.common.rules.RuleSetParser;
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

    @Test
    void withRedisAwayTheTotalsComeFromPostgres() {
        RosterRepository repo = mock(RosterRepository.class);
        when(repo.crewExists("C1")).thenReturn(true);
        when(repo.currentPairings(List.of("C1"))).thenReturn(Map.of("C1", Set.of()));
        when(repo.currentVersion()).thenReturn(118L);
        RuleSetProvider rules = mock(RuleSetProvider.class);
        when(rules.guard()).thenReturn(new LegalityGuard(RuleSetParser.bundledDefault()));
        StringRedisTemplate redis = mock(StringRedisTemplate.class);
        when(redis.opsForValue()).thenThrow(new RedisConnectionFailureException("connection refused"));
        var totals = new DutyTotals(repo, mock(DutyBuilder.class), rules, redis, new RosterProperties("t", false,
                Duration.ofHours(24), null, new RosterProperties.Outbox(true, 1, Duration.ofSeconds(1))),
                Clock.systemUTC());

        assertThat(totals.get("C1").rosterVersion()).as("read fails").isEqualTo(118);
        assertThat(totals.refresh("C1").rosterVersion()).as("write fails").isEqualTo(118);
    }
}
