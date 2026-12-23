// Author: Animesh Kumar Dubey
package com.animesh.payments;

import com.animesh.payments.config.CorridorProperties;
import java.math.BigDecimal;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Shared configuration for unit tests. */
public final class TestFixtures {
    private TestFixtures() {
    }

    public static CorridorProperties properties() {
        return new CorridorProperties(
                new CorridorProperties.Security(Map.of("key-1", "merchant-1")),
                new CorridorProperties.Policy("http://policy", Duration.ofMillis(500), "", 0, null),
                new CorridorProperties.Routing(3),
                new CorridorProperties.Compliance(List.of("Blocked Test Person"),
                        Map.of("INR-EUR", new BigDecimal("250000")), new BigDecimal("10000"),
                        Set.of("FAMILY", "TRADE", "OTHER")),
                new CorridorProperties.Simulation(42), new CorridorProperties.Events(true), null);
    }
}
