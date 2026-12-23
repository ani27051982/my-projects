// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import com.animesh.commerce.config.ServiceIdentity;
import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadFullException;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.time.Duration;
import java.util.Map;
import java.util.function.Supplier;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/**
 * Builds guarded callers of the private agent service: each has its own time limit, circuit breaker and
 * bulkhead, and signs in with this service's own identity, never with a browser token.
 */
@Component
@EnableConfigurationProperties(AgentProperties.class)
public class AgentCalls {
    private static final ParameterizedTypeReference<Map<String, Object>> JSON_OBJECT =
            new ParameterizedTypeReference<>() { };
    private final RestClient.Builder builder;
    private final AgentProperties settings;
    private final ClientRegistrationRepository registrations;
    private final CircuitBreakerRegistry breakers;
    private final BulkheadRegistry bulkheads;

    public AgentCalls(RestClient.Builder builder, AgentProperties settings, ClientRegistrationRepository registrations,
                      CircuitBreakerRegistry breakers, BulkheadRegistry bulkheads) {
        this.builder = builder;
        this.settings = settings;
        this.registrations = registrations;
        this.breakers = breakers;
        this.bulkheads = bulkheads;
    }

    /** A caller named {@code name}; the name is also the breaker's name in metrics and alerts. */
    Guarded guarded(String name, AgentProperties.Limits limits) {
        CircuitBreaker breaker = breakers.circuitBreaker(name, CircuitBreakerConfig.custom()
                .slidingWindowSize(limits.window()).minimumNumberOfCalls(limits.window()).failureRateThreshold(50)
                .waitDurationInOpenState(limits.pauseFor()).permittedNumberOfCallsInHalfOpenState(3)
                .automaticTransitionFromOpenToHalfOpenEnabled(true)
                // A refused document or event says nothing about the health of the service.
                .ignoreExceptions(AgentRequestRejectedException.class).build());
        Bulkhead bulkhead = bulkheads.bulkhead(name, BulkheadConfig.custom()
                .maxConcurrentCalls(limits.atOnce()).maxWaitDuration(Duration.ZERO).build());
        SimpleClientHttpRequestFactory limited = new SimpleClientHttpRequestFactory();
        limited.setConnectTimeout(limits.timeout());
        limited.setReadTimeout(limits.timeout());
        RestClient client = builder.clone().baseUrl(settings.baseUrl()).requestFactory(limited)
                .requestInterceptor(new ServiceIdentity(registrations, settings.clientRegistration(), limits.timeout()))
                .build();
        return new Guarded(client, breaker, bulkhead);
    }

    /** One kind of call with its own limits. */
    static final class Guarded {
        private final RestClient client;
        private final CircuitBreaker breaker;
        private final Bulkhead bulkhead;

        private Guarded(RestClient client, CircuitBreaker breaker, Bulkhead bulkhead) {
            this.client = client;
            this.breaker = breaker;
            this.bulkhead = bulkhead;
        }

        /**
         * @throws AgentRequestRejectedException the service refused the content, so a retry can't help
         * @throws AgentUnavailableException     the service failed, is too slow, busy or paused by the breaker
         */
        Map<String, Object> post(String path, Map<String, ?> request) {
            // The bulkhead sits outside, so a full one never counts as a failure of the service.
            Supplier<Map<String, Object>> call = Bulkhead.decorateSupplier(bulkhead,
                    CircuitBreaker.decorateSupplier(breaker, () -> send(path, request)));
            try {
                return call.get();
            } catch (CallNotPermittedException | BulkheadFullException refused) {
                throw new AgentUnavailableException();
            }
        }

        private Map<String, Object> send(String path, Map<String, ?> request) {
            try {
                Map<String, Object> result = client.post().uri(path).contentType(MediaType.APPLICATION_JSON)
                        .body(request).retrieve().body(JSON_OBJECT);
                if (result == null) throw new AgentUnavailableException();
                return result;
            } catch (HttpClientErrorException error) {
                // 400 and 422 are about the content. Any other 4xx, such as a refused sign-in, is a fault
                // in the deployment and counts as an outage.
                int status = error.getStatusCode().value();
                if (status == 400 || status == 422) throw new AgentRequestRejectedException();
                throw new AgentUnavailableException();
            } catch (RestClientException error) {
                throw new AgentUnavailableException();
            }
        }
    }
}
