// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.guard;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Objects;

/**
 * One leg of a duty period. A deadhead leg (crew riding as passengers) counts toward the flight
 * duty period but is neither a flight segment nor flight time.
 */
public record Leg(OffsetDateTime dep, OffsetDateTime arr, boolean deadhead) {

    public Leg {
        Objects.requireNonNull(dep, "dep");
        Objects.requireNonNull(arr, "arr");
        if (arr.isBefore(dep)) {
            throw new IllegalArgumentException("arrival before departure: " + dep + " -> " + arr);
        }
    }

    public static Leg flown(OffsetDateTime dep, OffsetDateTime arr) {
        return new Leg(dep, arr, false);
    }

    public Duration block() {
        return Duration.between(dep, arr);
    }
}
