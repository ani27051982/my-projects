// Author: Animesh Kumar Dubey
package com.animesh.payments.webhook;

import com.animesh.payments.outbox.ChannelSender;
import com.animesh.payments.outbox.OutboxEvent;
import io.github.resilience4j.bulkhead.Bulkhead;
import io.github.resilience4j.bulkhead.BulkheadConfig;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerConfig;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.net.URI;
import java.time.Clock;
import java.time.Duration;
import java.util.concurrent.TimeUnit;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

/**
 * Delivers signed webhooks. Every receiver host has its own circuit breaker and bulkhead, so a dead
 * or slow merchant pauses only its own deliveries. Paused deliveries do not use up their tries.
 */
@Component
public class WebhookSender implements ChannelSender {
    private static final Duration BUSY_WAIT = Duration.ofSeconds(1);
    private final RestClient http;
    private final WebhookProperties properties;
    private final CircuitBreakerRegistry breakers;
    private final BulkheadRegistry bulkheads;
    private final Clock clock;
    private final CircuitBreakerConfig breakerConfig;
    private final BulkheadConfig bulkheadConfig;

    public WebhookSender(RestClient webhookRestClient, WebhookProperties properties, CircuitBreakerRegistry breakers,
            BulkheadRegistry bulkheads, Clock clock) {
        this.http = webhookRestClient;
        this.properties = properties;
        this.breakers = breakers;
        this.bulkheads = bulkheads;
        this.clock = clock;
        // A window of 5 with a rate of 100 % opens after 5 failures in a row.
        this.breakerConfig = CircuitBreakerConfig.custom().slidingWindowSize(5).minimumNumberOfCalls(5)
                .failureRateThreshold(100).waitDurationInOpenState(properties.pauseFor())
                .permittedNumberOfCallsInHalfOpenState(1).build();
        this.bulkheadConfig = BulkheadConfig.custom().maxConcurrentCalls(properties.maxConcurrentPerHost())
                .maxWaitDuration(Duration.ZERO).build();
    }

    @Override
    public OutboxEvent.Channel channel() {
        return OutboxEvent.Channel.WEBHOOK;
    }

    @Override
    public void send(OutboxEvent event) {
        String host = URI.create(event.getDestination()).getHost();
        Bulkhead bulkhead = bulkheads.bulkhead("webhook-" + host, bulkheadConfig);
        if (!bulkhead.tryAcquirePermission()) {
            throw new PostponedException("Receiver busy", BUSY_WAIT);
        }
        try {
            CircuitBreaker breaker = breakers.circuitBreaker("webhook-" + host, breakerConfig);
            if (!breaker.tryAcquirePermission()) {
                throw new PostponedException("Receiver paused after repeated failures", properties.pauseFor());
            }
            long started = System.nanoTime();
            try {
                post(event);
                breaker.onSuccess(System.nanoTime() - started, TimeUnit.NANOSECONDS);
            } catch (RestClientException error) {
                breaker.onError(System.nanoTime() - started, TimeUnit.NANOSECONDS, error);
                throw error;
            }
        } finally {
            bulkhead.onComplete();
        }
    }

    private void post(OutboxEvent event) {
        if (!properties.allowHttp()) {
            PublicAddress.check(URI.create(event.getDestination()).getHost());
        }
        String secret = properties.secretFor(event.getMerchantId());
        long timestamp = clock.instant().getEpochSecond();
        HttpStatusCode answer = http.post().uri(URI.create(event.getDestination()))
                .contentType(MediaType.APPLICATION_JSON)
                .header("X-Corridor-Event", event.getEventType())
                .header("X-Corridor-Delivery", event.getId().toString())
                .headers(headers -> {
                    if (secret != null && !secret.isBlank()) {
                        headers.set("X-Corridor-Signature", "t=" + timestamp + ",v1="
                                + WebhookService.sign(secret, timestamp, event.getPayload()));
                    }
                })
                .body(event.getPayload()).retrieve().toBodilessEntity().getStatusCode();
        if (!answer.is2xxSuccessful()) {
            // Redirects are not followed, so a receiver that moved has not got the result.
            throw new RestClientException("The receiver answered HTTP " + answer.value());
        }
    }

    @Override
    public Duration firstWait() {
        return properties.initialBackoff();
    }

    @Override
    public int maxAttempts() {
        return properties.maxAttempts();
    }
}
