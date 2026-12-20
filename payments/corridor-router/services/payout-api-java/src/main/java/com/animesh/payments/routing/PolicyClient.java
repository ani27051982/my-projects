// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import com.animesh.payments.config.CorridorProperties;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;
import java.util.Map;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/** HTTP client for the Python route policy service. */
@Component
public class PolicyClient {
    private final RestClient client;
    private final String adminToken;

    public PolicyClient(RestClient policyRestClient, CorridorProperties properties) {
        this.client = policyRestClient;
        String token = properties.policy() == null ? null : properties.policy().adminToken();
        this.adminToken = token == null ? "" : token;
    }

    /**
     * Asks the policy which route to use.
     *
     * @throws NoRouteException when the policy says every allowed route is excluded or down
     * @throws RestClientException when the policy cannot be reached or answers with an error
     */
    public PolicyDecision choose(RouteRequest request) {
        try {
            return client.post().uri("/v1/route").contentType(MediaType.APPLICATION_JSON)
                    .body(request).retrieve().body(PolicyDecision.class);
        } catch (HttpClientErrorException error) {
            if (error.getStatusCode() == HttpStatus.CONFLICT) {
                throw new NoRouteException(error.getResponseBodyAsString());
            }
            throw error;
        }
    }

    /** Reports what happened on a route; returns the normalised failure reason, if any. */
    public Reason reportOutcome(String routeId, boolean success, long latencyMs, String reasonText) {
        try {
            OutcomeResponse response = client.post().uri("/v1/outcomes")
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(new OutcomeRequest(routeId, success, latencyMs, reasonText))
                    .retrieve().body(OutcomeResponse.class);
            return response == null ? null : response.reason();
        } catch (RestClientException error) {
            return null; // health feedback is best effort; the payout result is already stored
        }
    }

    /** Turns the routing kill switch on or off; operators call this through the admin API. */
    public Map<String, Object> setKillSwitch(boolean enabled) {
        return client.post().uri(b -> b.path("/v1/admin/kill-switch").queryParam("enabled", enabled).build())
                .header("X-Admin-Token", adminToken).retrieve().body(MAP);
    }

    public Map<String, Object> rollout() {
        return client.get().uri("/v1/admin/rollout").header("X-Admin-Token", adminToken)
                .retrieve().body(MAP);
    }

    public Map<String, Object> setRollout(String mode, int canaryPercent) {
        return client.post().uri("/v1/admin/rollout").header("X-Admin-Token", adminToken)
                .contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("mode", mode, "canary_percent", canaryPercent)).retrieve().body(MAP);
    }

    private static final ParameterizedTypeReference<Map<String, Object>> MAP =
            new ParameterizedTypeReference<>() {
            };

    public record RouteRequest(
            @JsonProperty("request_id") String requestId,
            @JsonProperty("context") Context context,
            @JsonProperty("candidates") List<RouteCandidate> candidates,
            @JsonProperty("exclude") List<String> exclude) {
    }

    public record Context(
            @JsonProperty("corridor") String corridor,
            @JsonProperty("amount") double amount,
            @JsonProperty("hour") int hour,
            @JsonProperty("weekday") boolean weekday,
            @JsonProperty("purpose") String purpose,
            @JsonProperty("merchant_tier") String merchantTier) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PolicyDecision(
            @JsonProperty("route_id") String routeId,
            @JsonProperty("propensities") Map<String, Double> propensities,
            @JsonProperty("policy_version") String policyVersion,
            @JsonProperty("mode") String mode,
            @JsonProperty("explored") boolean explored) {
    }

    public record OutcomeRequest(
            @JsonProperty("route_id") String routeId,
            @JsonProperty("success") boolean success,
            @JsonProperty("latency_ms") long latencyMs,
            @JsonProperty("reason_text") String reasonText) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record OutcomeResponse(@JsonProperty("reason") Reason reason) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record Reason(
            @JsonProperty("iso_code") String isoCode,
            @JsonProperty("confidence") double confidence,
            @JsonProperty("source") String source,
            @JsonProperty("needs_review") boolean needsReview) {
    }

    /** Every allowed route is excluded or down. */
    public static class NoRouteException extends RuntimeException {
        public NoRouteException(String message) {
            super(message);
        }
    }
}
