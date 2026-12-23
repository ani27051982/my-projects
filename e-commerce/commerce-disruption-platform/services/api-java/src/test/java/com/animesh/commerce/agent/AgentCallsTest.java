// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.animesh.commerce.PlatformTest;
import com.animesh.commerce.config.ServiceIdentity;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import io.micrometer.core.instrument.MeterRegistry;
import java.io.IOException;
import java.time.Duration;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpRequest;
import org.springframework.http.client.ClientHttpRequestExecution;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.client.registration.ClientRegistrationRepository;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.web.client.RestClient;

/** Time limit, breaker and bulkhead of one kind of call, over real HTTP. */
class AgentCallsTest extends PlatformTest {
    private static final AgentProperties.Limits LIMITS =
            new AgentProperties.Limits(Duration.ofMillis(500), 4, Duration.ofMillis(300), 1);
    @Autowired private AgentProperties settings;
    @Autowired private ClientRegistrationRepository registrations;
    @Autowired private RestClient.Builder builder;
    @Autowired private CircuitBreakerRegistry shared;
    @Autowired private MeterRegistry meters;
    private CircuitBreakerRegistry breakers;
    private AgentCalls.Guarded calls;

    @BeforeEach
    void fresh() {
        breakers = CircuitBreakerRegistry.ofDefaults();
        calls = new AgentCalls(builder, settings, registrations, breakers, BulkheadRegistry.ofDefaults())
                .guarded("test", LIMITS);
    }

    @Test
    void theServiceSignsInAndPassesTheAnswerOn() {
        AGENT.put("echo", body -> Map.of("got", body.get("a").asInt()));
        assertThat(calls.post("/internal/echo", Map.of("a", 5))).containsEntry("got", 5);
    }

    @Test
    void aRefusedContentIsNotAnOutage() {
        for (int status : new int[] {400, 422, 400, 422, 400}) {
            AGENT.put("x", body -> status);
            assertThatThrownBy(() -> calls.post("/x", Map.of())).isInstanceOf(AgentRequestRejectedException.class);
        }
        assertThat(breakers.circuitBreaker("test").getState()).isEqualTo(CircuitBreaker.State.CLOSED);
    }

    @Test
    void theBreakerOpensAfterFailuresAndClosesWhenTheServiceIsBack() throws Exception {
        for (Object answer : new Object[] {503, 403, 204}) {
            AGENT.put("x", body -> answer);
            assertThatThrownBy(() -> calls.post("/x", Map.of())).isInstanceOf(AgentUnavailableException.class);
        }
        AGENT.put("x", body -> {
            sleep(900);
            return Map.of();
        });
        long start = System.nanoTime();
        assertThatThrownBy(() -> calls.post("/x", Map.of())).isInstanceOf(AgentUnavailableException.class);
        assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofMillis(850));

        assertThat(breakers.circuitBreaker("test").getState()).isEqualTo(CircuitBreaker.State.OPEN);
        AGENT_CALLS.clear();
        assertThatThrownBy(() -> calls.post("/x", Map.of())).isInstanceOf(AgentUnavailableException.class);
        assertThat(AGENT_CALLS).as("nothing was sent while the breaker was open").isEmpty();

        AGENT.put("x", body -> Map.of("ok", true));
        Thread.sleep(400);
        for (int i = 0; i < 3; i++) calls.post("/x", Map.of());
        assertThat(breakers.circuitBreaker("test").getState()).isEqualTo(CircuitBreaker.State.CLOSED);
    }

    @Test
    void aFullBulkheadRefusesAtOnceAndDoesNotCountAsAFailure() throws Exception {
        CountDownLatch entered = new CountDownLatch(1);
        AGENT.put("slow", body -> {
            entered.countDown();
            sleep(300);
            return Map.of("ok", true);
        });
        var first = CompletableFuture.supplyAsync(() -> calls.post("/slow", Map.of()));
        entered.await(5, TimeUnit.SECONDS);
        assertThatThrownBy(() -> calls.post("/slow", Map.of())).isInstanceOf(AgentUnavailableException.class);
        assertThat(first.get()).containsEntry("ok", true);
        assertThat(breakers.circuitBreaker("test").getMetrics().getNumberOfFailedCalls()).isZero();
    }

    @Test
    void breakerStatesAreMetricsForTheAlerts() {
        shared.circuitBreaker("triage").transitionToForcedOpenState();
        try {
            assertThat(meters.get("resilience4j.circuitbreaker.state").tag("name", "triage").tag("state", "forced_open")
                    .gauge().value()).isEqualTo(1);
        } finally {
            shared.circuitBreaker("triage").reset();
        }
    }

    @Test
    void withoutASignInTheCallFailsLikeAnOutage() {
        ClientRegistration refused = ClientRegistration.withRegistrationId("r").clientId("c").clientSecret("s")
                .authorizationGrantType(AuthorizationGrantType.CLIENT_CREDENTIALS).tokenUri("http://127.0.0.1:1/token").build();
        ClientRegistration person = ClientRegistration.withRegistrationId("r").clientId("c")
                .authorizationGrantType(AuthorizationGrantType.JWT_BEARER).tokenUri("http://127.0.0.1:1/token").build();
        HttpRequest call = mock(HttpRequest.class);
        when(call.getHeaders()).thenReturn(new HttpHeaders());
        ClientHttpRequestExecution next = mock(ClientHttpRequestExecution.class);
        for (ClientRegistration registration : new ClientRegistration[] {refused, person}) {
            ServiceIdentity identity = new ServiceIdentity(id -> registration, "r", Duration.ofMillis(200));
            assertThatThrownBy(() -> identity.intercept(call, new byte[0], next)).isInstanceOf(IOException.class);
        }
        org.mockito.Mockito.verifyNoInteractions(next);
    }

    private static void sleep(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException stopped) {
            Thread.currentThread().interrupt();
        }
    }
}
