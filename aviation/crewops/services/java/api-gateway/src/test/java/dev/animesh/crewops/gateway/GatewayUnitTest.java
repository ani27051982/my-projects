// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.InetSocketAddress;
import java.util.List;
import java.util.concurrent.TimeoutException;

import org.junit.jupiter.api.Test;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.security.oauth2.jwt.NimbusReactiveJwtDecoder;
import org.springframework.security.oauth2.jwt.SupplierReactiveJwtDecoder;

import io.github.resilience4j.circuitbreaker.CallNotPermittedException;
import io.github.resilience4j.circuitbreaker.CircuitBreaker;

import dev.animesh.crewops.gateway.config.GatewayProperties;
import dev.animesh.crewops.gateway.web.FallbackControllerAccess;

class GatewayUnitTest {

    @Test
    void theKeyFallsBackToTheClientIpWithoutAToken() {
        var resolver = new dev.animesh.crewops.gateway.config.RateLimitConfigAccess().resolver();
        MockServerWebExchange withIp = MockServerWebExchange.from(MockServerHttpRequest.get("/forecast/x")
                .remoteAddress(new InetSocketAddress("10.1.2.3", 5555)));
        assertThat(resolver.resolve(withIp).block()).isEqualTo("ip:10.1.2.3");

        MockServerWebExchange unresolved = MockServerWebExchange.from(MockServerHttpRequest.get("/forecast/x")
                .remoteAddress(InetSocketAddress.createUnresolved("edge.local", 1)));
        assertThat(resolver.resolve(unresolved).block()).isEqualTo("ip:edge.local");

        MockServerWebExchange none = MockServerWebExchange.from(MockServerHttpRequest.get("/forecast/x"));
        assertThat(resolver.resolve(none).block()).startsWith("ip:");
    }

    @Test
    void theFallbackReasonFollowsTheFailure() {
        CircuitBreaker open = CircuitBreaker.ofDefaults("x");
        open.transitionToOpenState();
        assertThat(FallbackControllerAccess.reason(CallNotPermittedException.createCallNotPermittedException(open)))
                .isEqualTo("CIRCUIT_OPEN");
        assertThat(FallbackControllerAccess.reason(new TimeoutException())).isEqualTo("TIMEOUT");
        assertThat(FallbackControllerAccess.reason(null)).isEqualTo("UPSTREAM_ERROR");
    }

    @Test
    void withoutAJwksUriKeysComeFromDiscoveryOnFirstUse() {
        var config = new dev.animesh.crewops.gateway.config.SecurityConfigAccess();
        assertThat(config.decoder(new GatewayProperties(new GatewayProperties.Oidc("http://kc/realms/x", ""), List.of())))
                .isInstanceOf(SupplierReactiveJwtDecoder.class);
        assertThat(config.decoder(new GatewayProperties(new GatewayProperties.Oidc("http://kc/realms/x", null), List.of())))
                .isInstanceOf(SupplierReactiveJwtDecoder.class);
        assertThat(config.decoder(new GatewayProperties(
                new GatewayProperties.Oidc("http://kc/realms/x", "http://kc/certs"), List.of())))
                .isInstanceOf(NimbusReactiveJwtDecoder.class);
    }
}
