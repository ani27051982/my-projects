// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import com.animesh.payments.routing.PolicyClient.NoRouteException;
import com.animesh.payments.routing.PolicyClient.PolicyDecision;
import com.animesh.payments.routing.PolicyClient.RouteRequest;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClientException;

/**
 * Chooses a route through the policy service and falls back to the static cheapest-quote rule if
 * the policy is slow or unavailable, so a model outage never stops payouts.
 */
@Service
public class RouteSelector {
    public static final String FALLBACK_VERSION = "rules-fallback";
    private static final Logger LOG = LoggerFactory.getLogger(RouteSelector.class);
    private final PolicyClient policy;

    public RouteSelector(PolicyClient policy) {
        this.policy = policy;
    }

    /** Returns the selection, or empty when no allowed route remains. */
    public Optional<RouteSelection> select(RouteRequest request) {
        List<RouteCandidate> remaining = request.candidates().stream()
                .filter(c -> !request.exclude().contains(c.routeId())).toList();
        if (remaining.isEmpty()) {
            return Optional.empty();
        }
        try {
            PolicyDecision decision = policy.choose(request);
            if (decision != null && remaining.stream().anyMatch(c -> c.routeId().equals(decision.routeId()))) {
                return Optional.of(new RouteSelection(decision.routeId(), decision.propensities(),
                        decision.policyVersion(), decision.mode(), decision.explored()));
            }
            LOG.warn("Policy returned a route outside the allowed set; using the static rule");
        } catch (NoRouteException error) {
            return Optional.empty();
        } catch (RestClientException error) {
            LOG.warn("Route policy unavailable ({}); using the static rule", error.getMessage());
        }
        return Optional.of(cheapest(remaining, request.context().amount()));
    }

    static RouteSelection cheapest(List<RouteCandidate> candidates, double amount) {
        RouteCandidate best = candidates.stream()
                .min(Comparator.comparingDouble((RouteCandidate c) -> c.quotedCostBps(amount))
                        .thenComparing(RouteCandidate::routeId))
                .orElseThrow();
        Map<String, Double> propensities = new LinkedHashMap<>();
        candidates.forEach(c -> propensities.put(c.routeId(), c == best ? 1.0 : 0.0));
        return new RouteSelection(best.routeId(), propensities, FALLBACK_VERSION, "fallback", false);
    }

    public record RouteSelection(String routeId, Map<String, Double> propensities, String policyVersion,
            String mode, boolean explored) {
    }
}
