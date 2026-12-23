// Author: Animesh Kumar Dubey
package com.animesh.exam.policy;

import com.animesh.exam.domain.ApiExceptions.Unavailable;
import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import java.util.List;
import java.util.function.Supplier;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/**
 * Asks the AI service for policy passages. Reviewing goes on without them when it is down: after a few
 * failed calls the breaker opens, and reviewers hear at once that the search is not available.
 */
@Component
public class PolicySearchClient {
    public static final String BREAKER = "policy-search";
    private static final Logger log = LoggerFactory.getLogger(PolicySearchClient.class);
    private final RestClient http;
    private final CircuitBreaker breaker;
    private final Bulkhead bulkhead;

    public PolicySearchClient(RestClient.Builder builder, CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads,
            @Value("${exam.ai-service.url:http://localhost:8081}") String url,
            @Value("${exam.ai-service.pause-for:30s}") Duration pause) {
        SimpleClientHttpRequestFactory limited = new SimpleClientHttpRequestFactory();
        limited.setConnectTimeout(Duration.ofSeconds(1));
        limited.setReadTimeout(Duration.ofSeconds(3));
        this.http = builder.baseUrl(url).requestFactory(limited).build();
        this.breaker = breakers.circuitBreaker(BREAKER, CircuitBreakerConfig.custom()
                .slidingWindowSize(10).minimumNumberOfCalls(10).failureRateThreshold(50).waitDurationInOpenState(pause)
                .permittedNumberOfCallsInHalfOpenState(3).automaticTransitionFromOpenToHalfOpenEnabled(true).build());
        this.bulkhead = bulkheads.bulkhead(BREAKER, BulkheadConfig.custom()
                .maxConcurrentCalls(5).maxWaitDuration(Duration.ZERO).build());
    }

    public Passages search(String tenantId, String question) {
        // The bulkhead sits outside, so a full one never counts as a failure of the service.
        Supplier<Passages> guarded = Bulkhead.decorateSupplier(bulkhead,
                CircuitBreaker.decorateSupplier(breaker, () -> ask(tenantId, question)));
        try {
            return guarded.get();
        } catch (RestClientException | CallNotPermittedException | BulkheadFullException error) {
            log.warn("policy search failed errorType={}", error.getClass().getSimpleName());
            throw new Unavailable("policy search is not available right now");
        }
    }

    private Passages ask(String tenantId, String question) {
        return http.get().uri(uri -> uri.path("/v1/policies/search")
                        .queryParam("tenant_id", "{tenant}").queryParam("q", "{question}").build(tenantId, question))
                .retrieve().body(Passages.class);
    }

    public record Passages(List<Passage> passages) { }
    public record Passage(String documentId, String title, String section, String excerpt, double score) { }
}
