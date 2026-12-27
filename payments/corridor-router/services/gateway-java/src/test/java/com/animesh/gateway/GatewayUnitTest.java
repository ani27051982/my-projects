// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import io.micrometer.tracing.Tracer;
import java.net.InetSocketAddress;
import org.junit.jupiter.api.Test;
import org.mockito.Mockito;
import org.springframework.boot.SpringApplication;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

class GatewayUnitTest {
    @Test
    void withoutATraceTheRequestStillPasses() {
        MockServerWebExchange exchange = MockServerWebExchange.from(MockServerHttpRequest.get("/health"));
        StepVerifier.create(new IdentityFilter(Tracer.NOOP).filter(exchange, next -> Mono.empty())).verifyComplete();
        IdentityFilter untraced = new IdentityFilter(Mockito.mock(Tracer.class));
        StepVerifier.create(untraced.filter(exchange, next -> Mono.empty())).verifyComplete();
        assertThat(untraced.getOrder()).isNegative();
    }

    @Test
    void callersAreCountedByAHashOfTheirCredentials() {
        String byKey = RateLimitConfig.callerOf(MockServerWebExchange.from(
                MockServerHttpRequest.get("/").header("X-Api-Key", "secret"))).block();
        String byToken = RateLimitConfig.callerOf(MockServerWebExchange.from(
                MockServerHttpRequest.get("/").header("Authorization", "Bearer t"))).block();
        assertThat(byKey).hasSize(71).doesNotContain("secret").isNotEqualTo(byToken);
        assertThatThrownBy(() -> RateLimitConfig.hash("NOPE", "x")).isInstanceOf(IllegalStateException.class);
        assertThat(RateLimitConfig.addressOf(null)).isEqualTo("unknown");
        assertThat(RateLimitConfig.addressOf(new InetSocketAddress("10.0.0.1", 1))).isEqualTo("10.0.0.1");
    }

    private static String withToken(String header, String claim, String value) {
        Jwt jwt = Jwt.withTokenValue("t").header("alg", "none").claim(claim, value).build();
        return RateLimitConfig.callerOf(MockServerWebExchange.builder(MockServerHttpRequest.get("/")
                .header("Authorization", header)).principal(new JwtAuthenticationToken(jwt)).build()).block();
    }

    @Test
    void tokensCountForTheirOwner() {
        assertThat(withToken("Bearer 1", "merchant_id", "m")).isEqualTo(withToken("Bearer 2", "merchant_id", "m"));
        assertThat(withToken("Bearer 1", "sub", "anna")).isEqualTo(withToken("Bearer 2", "sub", "anna"))
                .isNotEqualTo(withToken("Bearer 1", "sub", "ravi"));
        assertThat(withToken("Bearer 1", "x", "y")).as("nobody named").isNotEqualTo(withToken("Bearer 2", "x", "y"));
    }

    /** Nobody checks these headers before the limit, and the id of a merchant is no secret. */
    @Test
    void aStrangerCannotCountInTheBucketOfAMerchant() {
        String merchant = withToken("Bearer 1", "merchant_id", "m");
        for (String header : new String[] {"X-Api-Key", "Authorization"}) {
            for (String guess : new String[] {"m", "token m", "token of m"}) {
                assertThat(RateLimitConfig.callerOf(MockServerWebExchange.from(
                        MockServerHttpRequest.get("/").header(header, guess))).block()).isNotEqualTo(merchant);
            }
        }
    }

    @Test
    void startsWithSpring() {
        try (var spring = Mockito.mockStatic(SpringApplication.class)) {
            GatewayApplication.main(new String[] {"--x"});
            spring.verify(() -> SpringApplication.run(GatewayApplication.class, "--x"));
        }
        assertThat(new GatewayApplication()).isNotNull();
    }
}
