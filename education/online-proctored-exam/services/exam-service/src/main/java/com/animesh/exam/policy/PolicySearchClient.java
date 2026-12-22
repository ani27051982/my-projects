// Author: Animesh Kumar Dubey
package com.animesh.exam.policy;

import com.animesh.exam.domain.ApiExceptions.Unavailable;
import java.time.Duration;
import java.util.List;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.http.client.ClientHttpRequestFactoryBuilder;
import org.springframework.boot.http.client.ClientHttpRequestFactorySettings;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/** Asks the AI service for policy passages. Reviewing goes on without them when it is down. */
@Component
public class PolicySearchClient {
    private static final Logger log = LoggerFactory.getLogger(PolicySearchClient.class);
    private final RestClient http;

    public PolicySearchClient(RestClient.Builder builder,
            @Value("${exam.ai-service.url:http://localhost:8081}") String url) {
        this.http = builder.baseUrl(url).requestFactory(ClientHttpRequestFactoryBuilder.jdk().build(
                ClientHttpRequestFactorySettings.defaults()
                        .withConnectTimeout(Duration.ofSeconds(1)).withReadTimeout(Duration.ofSeconds(3)))).build();
    }

    public Passages search(String tenantId, String question) {
        try {
            return http.get().uri(uri -> uri.path("/v1/policies/search")
                            .queryParam("tenant_id", "{tenant}").queryParam("q", "{question}").build(tenantId, question))
                    .retrieve().body(Passages.class);
        } catch (RestClientException error) {
            log.warn("policy search failed errorType={}", error.getClass().getSimpleName());
            throw new Unavailable("policy search is not available right now");
        }
    }

    public record Passages(List<Passage> passages) { }
    public record Passage(String documentId, String title, String section, String excerpt, double score) { }
}
