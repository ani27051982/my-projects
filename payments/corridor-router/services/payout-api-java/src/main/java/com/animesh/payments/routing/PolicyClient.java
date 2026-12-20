// Author: Animesh Kumar Dubey
package com.animesh.payments.routing;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import java.util.List;
import java.util.Map;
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

    public PolicyClient(RestClient policyRestClient) {
        this.client = policyRestClient;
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

    /** Reports what happened on a route; returns the ISO 20022 reason code for failures, if any. */
    public String reportOutcome(String routeId, boolean success, long latencyMs, String reasonText) {
        try {
            OutcomeResponse response = client.post().uri("/v1/outcomes")
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(new OutcomeRequest(routeId, success, latencyMs, reasonText))
                    .retrieve().body(OutcomeResponse.class);
            return response == null || response.reason() == null ? null : response.reason().isoCode();
        } catch (RestClientException error) {
            return null; // health feedback is best effort; the payout result is already stored
        }
    }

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
    public record Reason(@JsonProperty("iso_code") String isoCode) {
    }

    /** Every allowed route is excluded or down. */
    public static class NoRouteException extends RuntimeException {
        public NoRouteException(String message) {
            super(message);
        }
    }
}
