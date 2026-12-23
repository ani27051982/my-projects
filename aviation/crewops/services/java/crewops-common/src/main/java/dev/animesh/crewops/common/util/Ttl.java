// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.util;

import java.time.Duration;
import java.util.random.RandomGenerator;

/**
 * Every Redis TTL gets up to 10% random jitter so keys written together do not expire together.
 */
public final class Ttl {

    private Ttl() {
    }

    public static Duration withJitter(Duration base) {
        return withJitter(base, RandomGenerator.getDefault());
    }

    public static Duration withJitter(Duration base, RandomGenerator random) {
        long extra = (long) (base.toMillis() * 0.10 * random.nextDouble());
        return base.plusMillis(extra);
    }
}
