// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import java.io.IOException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpStatus;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.reactive.server.EntityExchangeResult;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.containers.Network;

import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.common.testing.FailureLab;
import dev.animesh.crewops.common.testing.FailureLab.Link;
import dev.animesh.crewops.gateway.ratelimit.StandardHeadersRateLimiter;

/**
 * The gateway's rate limiter with Redis behind Toxiproxy: standard RateLimit headers while Redis is
 * there, fail-open with a metric while it is cut off, limits back once it returns.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class RateLimiterFailureIT {

    static final Network NETWORK = Network.newNetwork();
    static final FailureLab LAB = FailureLab.startOrNull(NETWORK);
    static final Tokens TOKENS = new Tokens();
    static final StandIn STAND_IN = standIn();
    static Link redisLink;
    static GenericContainer<?> redis;

    static {
        STAND_IN.jwks = TOKENS.jwks();
        if (LAB != null) {
            redis = new GenericContainer<>("redis:7-alpine").withNetwork(NETWORK).withNetworkAliases("redis");
            redis.start();
            redisLink = LAB.link("redis", "redis:6379");
        }
    }

    @DynamicPropertySource
    static void props(DynamicPropertyRegistry r) {
        r.add("REDIS_HOST", () -> redisLink.host());
        r.add("REDIS_PORT", () -> redisLink.port());
        r.add("OIDC_ISSUER_URI", () -> Tokens.ISSUER);
        r.add("OIDC_JWK_SET_URI", () -> STAND_IN.url() + "/jwks");
        r.add("CREW_OPS_API_URI", STAND_IN::url);
        r.add("RATE_API_REPLENISH", () -> "1");
        r.add("RATE_API_BURST", () -> "3");
    }

    @LocalServerPort
    int port;

    @Autowired
    MeterRegistry meters;

    WebTestClient client;

    @BeforeAll
    static void requireToxiproxy() {
        FailureLab.assumeRunning(LAB);
    }

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(Duration.ofSeconds(20)).build();
    }

    @AfterEach
    void restore() {
        redisLink.restore();
    }

    @AfterAll
    static void stop() {
        STAND_IN.close();
        if (LAB != null) {
            LAB.close();
            redis.close();
        }
        NETWORK.close();
    }

    private EntityExchangeResult<byte[]> call(String token) {
        return client.get().uri("/api/v1/scenarios").headers(h -> h.setBearerAuth(token)).exchange()
                .expectBody().returnResult();
    }

    @Test
    void whileRedisIsThereAnswersCarryTheStandardHeadersAndA429CarriesRetryAfter() {
        String token = TOKENS.valid("limited-" + System.nanoTime());
        EntityExchangeResult<byte[]> first = call(token);
        assertThat(first.getStatus().value()).isEqualTo(200);
        assertThat(first.getResponseHeaders().getFirst("RateLimit-Policy")).isEqualTo("\"crew-ops-api\";q=3;w=3");
        assertThat(first.getResponseHeaders().getFirst("RateLimit")).isEqualTo("\"crew-ops-api\";r=2;t=1");
        assertThat(first.getResponseHeaders().getFirst("X-RateLimit-Remaining")).as("old names kept").isEqualTo("2");

        List<EntityExchangeResult<byte[]>> more = new ArrayList<>();
        for (int i = 0; i < 4; i++) {
            more.add(call(token));
        }
        EntityExchangeResult<byte[]> limited = more.stream()
                .filter(r -> r.getStatus().value() == HttpStatus.TOO_MANY_REQUESTS.value()).findFirst().orElseThrow();
        assertThat(limited.getResponseHeaders().getFirst("Retry-After")).isEqualTo("1");
        assertThat(limited.getResponseHeaders().getFirst("RateLimit")).startsWith("\"crew-ops-api\";r=0;");
    }

    @Test
    void withRedisCutOffRequestsAreLetThroughAndCountedThenLimitsComeBack() {
        double before = failOpen();
        redisLink.cut();
        String token = TOKENS.valid("during-outage-" + System.nanoTime());
        for (int i = 0; i < 6; i++) {
            long start = System.nanoTime();
            EntityExchangeResult<byte[]> result = call(token);
            assertThat(result.getStatus().value()).as("fail-open: let through").isEqualTo(200);
            assertThat(result.getResponseHeaders().getFirst(StandardHeadersRateLimiter.LIMIT_HEADER))
                    .as("state unknown: no RateLimit header").isNull();
            assertThat(Duration.ofNanos(System.nanoTime() - start)).isLessThan(Duration.ofSeconds(3));
        }
        assertThat(failOpen() - before).isGreaterThanOrEqualTo(6);

        redisLink.restore();
        String fresh = TOKENS.valid("after-outage-" + System.nanoTime());
        FailureLab.await(Duration.ofSeconds(30),
                () -> call(fresh).getResponseHeaders().getFirst(StandardHeadersRateLimiter.LIMIT_HEADER) != null,
                "rate limiting back after Redis returned");
    }

    private double failOpen() {
        var counter = meters.find("crewops.gateway.ratelimit.failopen").tag("route", "crew-ops-api").counter();
        return counter == null ? 0 : counter.count();
    }

    private static StandIn standIn() {
        try {
            return new StandIn();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
