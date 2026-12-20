// Author: Animesh Kumar Dubey
package com.animesh.payments.config;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.boot.context.properties.ConfigurationProperties;

/** Everything configurable about corridors, the policy service and compliance. */
@ConfigurationProperties("corridor")
public record CorridorProperties(Security security, Policy policy, Routing routing,
        Compliance compliance, Simulation simulation) {

    public record Security(Map<String, String> apiKeys) {
        public Security {
            apiKeys = apiKeys == null ? Map.of() : Map.copyOf(apiKeys);
        }
    }

    public record Policy(String baseUrl, Duration timeout, String adminToken) {
        public Policy {
            timeout = timeout == null ? Duration.ofMillis(800) : timeout;
        }
    }

    public record Routing(int maxAttempts) {
        public Routing {
            maxAttempts = maxAttempts <= 0 ? 3 : maxAttempts;
        }
    }

    public record Compliance(List<String> sanctionedNames, Map<String, BigDecimal> corridorLimits,
            BigDecimal purposeRequiredAbove, Set<String> purposes) {
        public Compliance {
            sanctionedNames = sanctionedNames == null ? List.of() : List.copyOf(sanctionedNames);
            corridorLimits = corridorLimits == null ? Map.of() : Map.copyOf(corridorLimits);
            purposes = purposes == null ? Set.of() : Set.copyOf(purposes);
        }
    }

    public record Simulation(long seed) {
    }
}
