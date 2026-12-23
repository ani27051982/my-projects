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
        Compliance compliance, Simulation simulation, Events events, Saga saga) {
    public CorridorProperties {
        events = events == null ? new Events(false) : events;
        saga = saga == null ? new Saga(null, null, null) : saga;
    }

    public record Security(Map<String, String> apiKeys) {
        public Security {
            apiKeys = apiKeys == null ? Map.of() : Map.copyOf(apiKeys);
        }
    }

    /** @param clientRegistration the OAuth2 client used to sign in to the policy; blank for none */
    public record Policy(String baseUrl, Duration timeout, String clientRegistration, int maxConcurrent,
            Duration pauseFor) {
        public Policy {
            timeout = timeout == null ? Duration.ofMillis(800) : timeout;
            clientRegistration = clientRegistration == null ? "" : clientRegistration;
            maxConcurrent = maxConcurrent <= 0 ? 50 : maxConcurrent;
            pauseFor = pauseFor == null ? Duration.ofSeconds(15) : pauseFor;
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

    public record Events(boolean enabled) {
    }

    /**
     * @param answerWithin how long a payout request waits for a final result before it answers 202
     * @param staleAfter an open payout untouched for this long is picked up again; it must be longer
     *     than the longest wait between two status requests
     * @param resolutionWait how long a held payout listens for its operator before it listens again
     */
    public record Saga(Duration answerWithin, Duration staleAfter, Duration resolutionWait) {
        public Saga {
            answerWithin = answerWithin == null ? Duration.ofSeconds(3) : answerWithin;
            staleAfter = staleAfter == null ? Duration.ofMinutes(15) : staleAfter;
            resolutionWait = resolutionWait == null ? Duration.ofHours(24) : resolutionWait;
        }
    }
}
