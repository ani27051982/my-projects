// Author: Animesh Kumar Dubey
package dev.animesh.crewops.gateway;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

import java.io.IOException;
import java.net.ServerSocket;
import java.net.URI;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;

import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.testcontainers.containers.GenericContainer;

import io.github.resilience4j.circuitbreaker.CircuitBreaker;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import io.micrometer.observation.Observation;
import io.micrometer.observation.ObservationHandler;
import io.micrometer.observation.ObservationRegistry;

import dev.animesh.crewops.gateway.web.CorrelationIdFilter;

/**
 * The gateway end to end: a real Redis in Testcontainers for the rate limiter, a stand-in HTTP
 * server for the downstream services and for the realm's JWKS, and real signed JWTs.
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
class GatewayIT {

    @ServiceConnection(name = "redis")
    static final GenericContainer<?> REDIS = new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);

    static final StandIn STAND_IN;
    static final Tokens TOKENS = new Tokens();
    static final int CLOSED_PORT = freePort();

    static {
        REDIS.start();
        try {
            STAND_IN = new StandIn();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
        STAND_IN.jwks = TOKENS.jwks();
    }

    @DynamicPropertySource
    static void props(DynamicPropertyRegistry r) {
        r.add("OIDC_ISSUER_URI", () -> Tokens.ISSUER);
        r.add("OIDC_JWK_SET_URI", () -> STAND_IN.url() + "/jwks");
        r.add("CREW_OPS_API_URI", STAND_IN::url);
        r.add("RISK_ENGINE_URI", STAND_IN::url);
        r.add("BRIEFING_SERVICE_URI", STAND_IN::url);
        r.add("NOTAM_SERVICE_URI", STAND_IN::url);
        r.add("NOTIFICATION_SERVICE_URI", STAND_IN::url);
        r.add("DELAY_FORECASTER_URI", () -> "http://127.0.0.1:" + CLOSED_PORT);
        r.add("RATE_API_REPLENISH", () -> "1000");
        r.add("RATE_API_BURST", () -> "1000");
        r.add("RATE_RISK_REPLENISH", () -> "1000");
        r.add("RATE_RISK_BURST", () -> "1000");
        r.add("RATE_BRIEFINGS_REPLENISH", () -> "1000");
        r.add("RATE_BRIEFINGS_BURST", () -> "1000");
        r.add("RATE_FORECAST_REPLENISH", () -> "1000");
        r.add("RATE_FORECAST_BURST", () -> "1000");
        r.add("RATE_WS_REPLENISH", () -> "1");
        r.add("RATE_WS_BURST", () -> "3");
        r.add("GATEWAY_RESPONSE_TIMEOUT", () -> "1s");
        r.add("BREAKER_TIMEOUT", () -> "2s");
        r.add("BREAKER_WINDOW", () -> "4");
        r.add("BREAKER_MIN_CALLS", () -> "4");
        r.add("BREAKER_WAIT_OPEN", () -> "60s");
    }

    @LocalServerPort
    int port;

    @Autowired
    CircuitBreakerRegistry breakers;

    @Autowired
    ObservationRegistry observations;

    WebTestClient client;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(Duration.ofSeconds(20)).build();
        STAND_IN.reset();
        breakers.getAllCircuitBreakers().forEach(CircuitBreaker::reset);
    }

    @AfterAll
    static void stop() {
        STAND_IN.close();
    }

    // --- (c) the token check at the edge -------------------------------------------------------

    @Test
    void aRequestWithoutATokenIsRefusedAtTheGateway() {
        client.get().uri("/api/v1/scenarios").exchange()
                .expectStatus().isUnauthorized()
                .expectHeader().exists(HttpHeaders.WWW_AUTHENTICATE)
                .expectHeader().exists(CorrelationIdFilter.HEADER);
        assertThat(STAND_IN.seen).isEmpty();
    }

    @Test
    void expiredForeignAndWrongIssuerTokensAreRefused() {
        for (String bad : List.of(TOKENS.expired("u1"), TOKENS.signedByStranger("u1"), TOKENS.wrongIssuer("u1"),
                "not-a-jwt")) {
            client.get().uri("/api/v1/scenarios").headers(h -> h.setBearerAuth(bad)).exchange()
                    .expectStatus().isUnauthorized();
        }
        assertThat(STAND_IN.seen).noneMatch(s -> s.path().startsWith("/api"));
    }

    @Test
    void aValidTokenIsRoutedWithItsTokenAndACorrelationId() {
        String token = TOKENS.valid("ops-anna");
        client.get().uri("/api/v1/scenarios")
                .headers(h -> {
                    h.setBearerAuth(token);
                    h.set("X-Service-Token", "smuggled");
                    h.set(CorrelationIdFilter.HEADER, "abc-123");
                })
                .exchange()
                .expectStatus().isOk()
                .expectHeader().valueEquals(CorrelationIdFilter.HEADER, "abc-123")
                .expectBody().jsonPath("$.path").isEqualTo("/api/v1/scenarios");

        StandIn.Seen seen = STAND_IN.seen.stream().filter(s -> s.path().equals("/api/v1/scenarios")).findFirst()
                .orElseThrow();
        assertThat(seen.header("Authorization")).isEqualTo("Bearer " + token);
        assertThat(seen.header(CorrelationIdFilter.HEADER)).isEqualTo("abc-123");
        assertThat(seen.header("X-Service-Token")).as("service token stripped at the edge").isNull();
    }

    @Test
    void anUnsafeCorrelationIdIsReplaced() {
        String echoed = client.get().uri("/api/v1/scenarios")
                .headers(h -> {
                    h.setBearerAuth(TOKENS.valid("ops-anna"));
                    h.set(CorrelationIdFilter.HEADER, "bad id\twith spaces");
                })
                .exchange().expectStatus().isOk()
                .returnResult(String.class).getResponseHeaders().getFirst(CorrelationIdFilter.HEADER);
        assertThat(echoed).matches("[0-9a-f-]{36}");
    }

    @Test
    void rosterServiceIsNotRoutedPublicly() {
        client.get().uri("/rosters/version").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                .expectStatus().isNotFound();
        client.post().uri("/rosters/apply").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                .expectStatus().isNotFound();
        assertThat(STAND_IN.seen).noneMatch(s -> s.path().startsWith("/rosters"));
    }

    @Test
    void theWebSocketPathTakesTheTokenFromTheQueryButOtherPathsDoNot() {
        String token = TOKENS.valid("crew-c041");
        client.get().uri("/ws/messages?access_token={t}", token).exchange().expectStatus().isOk();
        client.get().uri("/api/v1/scenarios?access_token={t}", token).exchange().expectStatus().isUnauthorized();
    }

    @Test
    void probesAndMetricsNeedNoToken() {
        client.get().uri("/actuator/health/liveness").exchange().expectStatus().isOk();
        client.get().uri("/api/v1/scenarios").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                .expectStatus().isOk();
        String metrics = client.get().uri("/actuator/prometheus").exchange().expectStatus().isOk()
                .expectBody(String.class).returnResult().getResponseBody();
        assertThat(metrics).contains("resilience4j_circuitbreaker_state").contains("name=\"crew-ops-api\"");
        client.get().uri("/actuator/circuitbreakers").exchange().expectStatus().isUnauthorized();
    }

    // --- (b) rate limit at the gateway ---------------------------------------------------------

    @Test
    void theRateLimitAnswers429OncePersonUsedTheirBurst() {
        String token = TOKENS.valid("busy-user-" + System.nanoTime());
        List<Integer> statuses = new ArrayList<>();
        for (int i = 0; i < 6; i++) {
            statuses.add(client.get().uri("/ws/rate").headers(h -> h.setBearerAuth(token)).exchange()
                    .returnResult(String.class).getStatus().value());
        }
        assertThat(statuses.subList(0, 3)).containsOnly(200);
        assertThat(statuses).contains(HttpStatus.TOO_MANY_REQUESTS.value());

        // The bucket is per subject: someone else is not slowed down.
        client.get().uri("/ws/rate").headers(h -> h.setBearerAuth(TOKENS.valid("calm-user-" + System.nanoTime())))
                .exchange().expectStatus().isOk();
    }

    // --- circuit breaker, fallback, retry, timeout ---------------------------------------------

    @Test
    void anUnreachableServiceGetsTheFallbackAndThenTheBreakerOpens() {
        String token = TOKENS.valid("ops-anna");
        for (int i = 0; i < 4; i++) {
            client.post().uri("/forecast/legs").headers(h -> h.setBearerAuth(token)).exchange()
                    .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE)
                    .expectHeader().valueEquals(HttpHeaders.RETRY_AFTER, "10")
                    .expectBody()
                    .jsonPath("$.status").isEqualTo("DEGRADED")
                    .jsonPath("$.route").isEqualTo("delay-forecaster")
                    .jsonPath("$.reason").isEqualTo("UPSTREAM_ERROR")
                    .jsonPath("$.correlation_id").exists();
        }
        assertThat(breakers.circuitBreaker("delay-forecaster").getState()).isEqualTo(CircuitBreaker.State.OPEN);
        client.post().uri("/forecast/legs").headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE)
                .expectBody().jsonPath("$.reason").isEqualTo("CIRCUIT_OPEN");
        assertThat(breakers.circuitBreaker("crew-ops-api").getState()).isEqualTo(CircuitBreaker.State.CLOSED);
    }

    @Test
    void aGetIsRetriedButAPostIsNot() {
        String token = TOKENS.valid("ops-anna");
        client.get().uri("/api/v1/flaky-once").headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.try").isEqualTo(2);
        assertThat(STAND_IN.hits("/api/v1/flaky-once")).isEqualTo(2);

        client.post().uri("/api/v1/down").headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE)
                .expectBody().jsonPath("$.status").isEqualTo("DEGRADED").jsonPath("$.route").isEqualTo("crew-ops-api");
        assertThat(STAND_IN.hits("/api/v1/down")).isEqualTo(1);
    }

    @Test
    void aSlowServiceTimesOutIntoTheFallback() {
        client.post().uri("/notams/slow").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE)
                .expectBody().jsonPath("$.route").isEqualTo("notam-service");
    }

    /** Each takes 2.5 s here; every other route gives up after GATEWAY_RESPONSE_TIMEOUT (1 s in this test). */
    @Test
    void anApprovalABriefingAndANotamReadingMayTakeAsLongAsTheirServiceNeeds() {
        for (String path : List.of("/api/v1/scenarios/sc-1/approve", "/briefings", "/notams/parse")) {
            client.post().uri(path + "?slow=1").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                    .expectStatus().isOk().expectBody().jsonPath("$.path").isEqualTo(path);
        }
    }

    /** Reads that fail open the breaker of the reads; a controller must still be able to decide. */
    @Test
    void decisionsHaveABreakerOfTheirOwn() {
        String token = TOKENS.valid("ops-anna");
        for (int i = 0; i < 4; i++) {
            client.post().uri("/api/v1/down").headers(h -> h.setBearerAuth(token)).exchange()
                    .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        }
        assertThat(breakers.circuitBreaker("crew-ops-api").getState()).isEqualTo(CircuitBreaker.State.OPEN);
        for (String path : List.of("/api/v1/scenarios/sc-1/approve", "/api/v1/scenarios/sc-1/reject",
                "/api/v1/scenarios/sc-1/resolve", "/api/v1/change-requests/cr-1/approve")) {
            client.post().uri(path).headers(h -> h.setBearerAuth(token)).exchange().expectStatus().isOk();
        }
    }

    // --- paths ---------------------------------------------------------------------------------

    /** The ids have a slash (A0412/26), which no path may carry encoded: the review sends them in the body. */
    @Test
    void aNotamReviewReachesTheService() {
        String token = TOKENS.valid("dispatcher-1");
        client.post().uri("/notams/review/confirm").headers(h -> h.setBearerAuth(token))
                .contentType(MediaType.APPLICATION_JSON).bodyValue("{\"notam_id\": \"A0412/26\"}").exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.path").isEqualTo("/notams/review/confirm");
        client.post().uri(URI.create("http://localhost:" + port + "/notams/A0412%2F26/confirm"))
                .headers(h -> h.setBearerAuth(token)).exchange().expectStatus().isBadRequest();
    }

    /** risk-engine serves /board/latest and /runs; its other paths are internal. */
    @Test
    void riskPathsLoseTheirPrefix() {
        String token = TOKENS.valid("ops-anna");
        client.get().uri("/risk/board/latest").headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.path").isEqualTo("/board/latest");
        client.get().uri("/risk/runs/run-7").headers(h -> h.setBearerAuth(token)).exchange()
                .expectStatus().isOk().expectBody().jsonPath("$.path").isEqualTo("/runs/run-7");
        client.get().uri("/risk/consumer").headers(h -> h.setBearerAuth(token)).exchange().expectStatus().isNotFound();
    }

    @Test
    void crewMessagesAndAcknowledgementsAreRouted() {
        String token = TOKENS.valid("crew-1");
        client.get().uri("/messages?crewId=C-041").headers(h -> h.setBearerAuth(token)).exchange().expectStatus().isOk();
        client.post().uri("/acks/m-1").headers(h -> h.setBearerAuth(token)).exchange().expectStatus().isOk();
        assertThat(STAND_IN.seen).extracting(StandIn.Seen::path).contains("/messages", "/acks/m-1");
    }

    /** The token in the query of /ws/** must not end up in a trace, where everyone who reads traces could use it. */
    @Test
    void noSpanCarriesTheTokenOfTheQuery() {
        List<String> recorded = new CopyOnWriteArrayList<>();
        observations.observationConfig().observationHandler(new ObservationHandler<>() {
            @Override
            public void onStop(Observation.Context context) {
                context.getAllKeyValues().forEach(kv -> recorded.add(kv.getKey() + "=" + kv.getValue()));
            }

            @Override
            public boolean supportsContext(Observation.Context context) {
                return true;
            }
        });
        client.get().uri("/ws/notifications?access_token={t}", TOKENS.valid("ops-traced")).exchange().expectStatus().isOk();
        await().atMost(Duration.ofSeconds(10)).untilAsserted(() ->
                assertThat(recorded).anyMatch(kv -> kv.startsWith("http.uri=") && kv.endsWith("/ws/notifications")));
        assertThat(recorded).noneMatch(kv -> kv.contains("access_token"));
    }

    @Test
    void theFallbackNamesOnlyKnownLookingRoutes() {
        client.get().uri("/fallback/NOT_A_ROUTE").headers(h -> h.setBearerAuth(TOKENS.valid("ops-anna"))).exchange()
                .expectStatus().isEqualTo(HttpStatus.SERVICE_UNAVAILABLE)
                .expectBody().jsonPath("$.route").isEqualTo("unknown");
    }

    private static int freePort() {
        try (ServerSocket s = new ServerSocket(0)) {
            return s.getLocalPort();
        } catch (IOException e) {
            throw new IllegalStateException(e);
        }
    }
}
