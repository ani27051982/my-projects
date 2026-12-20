// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/** Calls the private Python agent service with a service credential, never a browser token. */
@Component
public class AgentAnalysisClient {
    private static final ParameterizedTypeReference<Map<String, Object>> JSON_OBJECT =
            new ParameterizedTypeReference<>() { };

    private final RestClient client;
    private final String serviceToken;

    public AgentAnalysisClient(
            RestClient.Builder builder,
            @Value("${AGENT_SERVICE_URL:http://localhost:8001}") String baseUrl,
            @Value("${AGENT_SERVICE_TOKEN:}") String serviceToken) {
        this.client = builder.baseUrl(baseUrl).build();
        this.serviceToken = serviceToken;
    }

    public Map<String, Object> analyze(Map<String, ?> request) {
        return post("/internal/v1/disruptions/analyze", request);
    }

    /** Indexes one knowledge document; the caller has already fixed the tenant from the signed token. */
    public Map<String, Object> ingest(Map<String, ?> document) {
        return post("/internal/v1/knowledge/documents", document);
    }

    /** Triage and anomaly score for one operational event; advisory only. */
    public Map<String, Object> assessEvent(Map<String, ?> event) {
        return post("/internal/v1/events/assess", event);
    }

    private Map<String, Object> post(String path, Map<String, ?> request) {
        if (serviceToken.isBlank()) throw new AgentUnavailableException();
        try {
            Map<String, Object> result = client.post()
                    .uri(path)
                    .contentType(MediaType.APPLICATION_JSON)
                    .header("X-Service-Token", serviceToken)
                    .body(request)
                    .retrieve()
                    .body(JSON_OBJECT);
            if (result == null) throw new AgentUnavailableException();
            return result;
        } catch (HttpClientErrorException error) {
            // 400/422: the agent service rejected the payload, so retrying the same input cannot succeed.
            // Any other 4xx (such as a wrong service token) is a deployment fault, reported as unavailable.
            int status = error.getStatusCode().value();
            if (status == 400 || status == 422) throw new AgentRequestRejectedException();
            throw new AgentUnavailableException();
        } catch (RestClientException error) {
            throw new AgentUnavailableException();
        }
    }
}
