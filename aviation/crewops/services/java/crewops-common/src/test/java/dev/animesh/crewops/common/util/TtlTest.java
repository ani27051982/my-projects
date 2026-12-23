// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.util;

import static org.assertj.core.api.Assertions.assertThat;

import java.time.Duration;
import java.util.random.RandomGenerator;

import org.junit.jupiter.api.RepeatedTest;
import org.junit.jupiter.api.Test;

class TtlTest {

    @RepeatedTest(20)
    void jitterStaysWithinTenPercent() {
        Duration ttl = Ttl.withJitter(Duration.ofHours(24));
        assertThat(ttl).isBetween(Duration.ofHours(24), Duration.ofMinutes((long) (24 * 60 * 1.1)));
    }

    @Test
    void jitterUsesTheGivenRandomSource() {
        RandomGenerator max = () -> Long.MAX_VALUE;
        RandomGenerator fixed = new RandomGenerator() {
            @Override
            public long nextLong() {
                return 0;
            }

            @Override
            public double nextDouble() {
                return 0.5;
            }
        };
        assertThat(Ttl.withJitter(Duration.ofSeconds(100), fixed)).isEqualTo(Duration.ofSeconds(105));
        assertThat(max).isNotNull();
    }
}
