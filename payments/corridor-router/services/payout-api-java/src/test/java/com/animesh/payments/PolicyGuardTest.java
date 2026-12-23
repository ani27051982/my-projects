// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyBoolean;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.payments.config.ResilienceConfig;
import com.animesh.payments.config.ServiceIdentity;
import com.animesh.payments.routing.PolicyClient;
import com.animesh.payments.routing.PolicyClient.NoRouteException;
import com.animesh.payments.routing.PolicyClient.Reason;
import com.animesh.payments.routing.PolicyGuard;
import com.sun.net.httpserver.HttpServer;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.net.InetSocketAddress;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.client.registration.ClientRegistration;
import org.springframework.security.oauth2.client.registration.InMemoryClientRegistrationRepository;
import org.springframework.security.oauth2.core.AuthorizationGrantType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;

class PolicyGuardTest {
    private final PolicyClient policy = mock(PolicyClient.class);
    private final CircuitBreakerRegistry breakers =
            ReflectionTestUtils.invokeMethod(new ResilienceConfig(), "circuitBreakers");
    private final PolicyGuard guard = new PolicyGuard(policy, breakers, BulkheadRegistry.ofDefaults(),
            TestFixtures.properties());

    @Test
    void whenThePolicyIsDownItIsAskedTwentyTimesAndThenLeftAlone() {
        when(policy.choose(any())).thenThrow(new ResourceAccessException("timeout"));
        for (int i = 0; i < 50; i++) {
            assertThat(guard.choose(RoutingTests.request(List.of()))).isEmpty();
        }
        verify(policy, times(20)).choose(any());
        assertThat(guard.reportOutcome("r", false, 1, "x")).as("the same breaker covers feedback").isEmpty();
        verify(policy, times(0)).reportOutcome(anyString(), anyBoolean(), anyLong(), anyString());
    }

    @Test
    void noRouteIsAnAnswerAndNotAFailure() {
        when(policy.choose(any())).thenThrow(new NoRouteException("none"));
        for (int i = 0; i < 40; i++) {
            assertThatThrownBy(() -> guard.choose(RoutingTests.request(List.of())))
                    .isInstanceOf(NoRouteException.class);
        }
        verify(policy, times(40)).choose(any());
    }

    @Test
    void reasonsPassThrough() {
        Reason reason = new Reason("TM01", 0.7, "rules", false);
        when(policy.reportOutcome("r", false, 1, "timeout")).thenReturn(reason);
        assertThat(guard.reportOutcome("r", false, 1, "timeout")).contains(reason);
        assertThat(guard.reportOutcome("r", true, 1, null)).isEmpty();
    }

    private static RestClient signedIn(String tokenUri, String target) {
        var registrations = new InMemoryClientRegistrationRepository(ClientRegistration
                .withRegistrationId("route-policy").clientId("corridor-payout-api").clientSecret("s")
                .authorizationGrantType(AuthorizationGrantType.CLIENT_CREDENTIALS).tokenUri(tokenUri).build());
        return RestClient.builder().baseUrl(target)
                .requestInterceptor(new ServiceIdentity(registrations, "route-policy", Duration.ofMillis(500)))
                .build();
    }

    @Test
    void serviceCallsCarryATokenThatIsFetchedOnce() throws Exception {
        List<String> seen = new CopyOnWriteArrayList<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/token", exchange -> {
            seen.add("token " + new String(exchange.getRequestBody().readAllBytes()));
            byte[] body = "{\"access_token\":\"abc\",\"token_type\":\"Bearer\",\"expires_in\":300}".getBytes();
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.createContext("/api", exchange -> {
            seen.add("api " + exchange.getRequestHeaders().getFirst("Authorization"));
            exchange.sendResponseHeaders(204, -1);
            exchange.close();
        });
        server.createContext("/refuses", exchange -> {
            exchange.sendResponseHeaders(401, -1);
            exchange.close();
        });
        server.start();
        try {
            String base = "http://127.0.0.1:" + server.getAddress().getPort();
            RestClient client = signedIn(base + "/token", base);
            client.get().uri("/api").retrieve().toBodilessEntity();
            client.get().uri("/api").retrieve().toBodilessEntity();
            assertThat(seen).containsExactly("token grant_type=client_credentials", "api Bearer abc",
                    "api Bearer abc");
            RestClient refused = signedIn(base + "/refuses", base);
            assertThatThrownBy(() -> refused.get().uri("/api").retrieve().toBodilessEntity())
                    .as("no sign-in looks like any other failed call").isInstanceOf(ResourceAccessException.class);
        } finally {
            server.stop(0);
        }
    }
}
