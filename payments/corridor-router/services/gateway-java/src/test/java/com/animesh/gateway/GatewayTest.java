// Author: Animesh Kumar Dubey
package com.animesh.gateway;

import static org.assertj.core.api.Assertions.assertThat;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.JWSAlgorithm;
import com.nimbusds.jose.JWSHeader;
import com.nimbusds.jose.crypto.RSASSASigner;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.nimbusds.jwt.JWTClaimsSet;
import com.nimbusds.jwt.SignedJWT;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import io.micrometer.core.instrument.MeterRegistry;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpRequest.BodyPublishers;
import java.net.http.HttpResponse;
import java.net.http.HttpResponse.BodyHandlers;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.Date;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import java.util.stream.Stream;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.context.ApplicationContext;
import org.springframework.mock.http.server.reactive.MockServerHttpRequest;
import org.springframework.mock.web.server.MockServerWebExchange;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.testcontainers.containers.GenericContainer;
import reactor.core.publisher.Mono;

/** The gateway as it runs: real HTTP on both sides, a real Redis and tokens signed by a stub issuer. */
@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT, properties = {
        "spring.cloud.gateway.server.webflux.httpclient.response-timeout=700ms", "gateway.limiter-check=PT0.2S",
        "management.server.port=0", "MAX_CONCURRENT_CALLS=60", "management.logging.export.otlp.enabled=true",
        "management.tracing.export.enabled=true", "spring.data.redis.timeout=2s",
        "management.opentelemetry.logging.export.schedule-delay=PT0.2S",
        "resilience4j.circuitbreaker.instances.payout-api.wait-duration-in-open-state=60s"})
@DirtiesContext
class GatewayTest {
    private static final GenericContainer<?> REDIS = new GenericContainer<>("redis:8-alpine").withExposedPorts(6379);
    private static final List<String> SEEN = new CopyOnWriteArrayList<>();
    private static final List<String> LOGS = new CopyOnWriteArrayList<>();
    private static final RSAKey KEY = key();
    private static final HttpServer STUB = start();
    private static volatile int code;
    private static volatile long delay;
    private final HttpClient http = HttpClient.newHttpClient();
    @Value("${local.server.port}")
    private int port;
    @Value("${local.management.port}")
    private int managementPort;
    @Autowired
    private CircuitBreakerRegistry breakers;
    @Autowired
    private BulkheadRegistry bulkheads;
    @Autowired
    private MeterRegistry meters;
    @Autowired
    private ApplicationContext context;
    @Autowired
    private LogExport logExport;

    private static RSAKey key() {
        try {
            return new RSAKeyGenerator(2048).keyID("k1").generate();
        } catch (JOSEException error) {
            throw new IllegalStateException(error);
        }
    }

    private static HttpServer start() {
        REDIS.start();
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
            server.createContext("/certs", exchange -> answer(exchange, 200, new JWKSet(KEY.toPublicJWK()).toString()));
            server.createContext("/v1/traces", exchange -> answer(exchange, 200, "{}"));
            server.createContext("/v1/logs", exchange -> {
                LOGS.add(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                answer(exchange, 200, "{}");
            });
            server.createContext("/api", exchange -> {
                var headers = exchange.getRequestHeaders();
                SEEN.add(exchange.getRequestMethod() + " " + exchange.getRequestURI() + " merchant="
                        + headers.getFirst("X-Merchant-Id") + " trace=" + headers.getFirst("traceparent"));
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException stopped) {
                    Thread.currentThread().interrupt();
                }
                answer(exchange, code, "{\"ok\":true}");
            });
            server.start();
            return server;
        } catch (IOException error) {
            throw new IllegalStateException(error);
        }
    }

    private static void answer(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.getResponseHeaders().add("Server", "secret-version");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        String stub = "http://127.0.0.1:" + STUB.getAddress().getPort();
        registry.add("PAYOUT_API_URL", () -> stub);
        registry.add("OIDC_ISSUER_URI", () -> "http://issuer/realms/corridor");
        registry.add("OIDC_JWK_SET_URI", () -> stub + "/certs");
        registry.add("REDIS_URL", () -> "redis://" + REDIS.getHost() + ":" + REDIS.getMappedPort(6379));
        registry.add("OTEL_EXPORTER_OTLP_ENDPOINT", () -> stub);
    }

    @BeforeEach
    void reset() {
        SEEN.clear();
        code = 200;
        delay = 0;
        breakers.circuitBreaker("payout-api").reset();
    }

    private HttpResponse<String> call(String method, String path, String body, String... headers) throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .method(method, body == null ? BodyPublishers.noBody() : BodyPublishers.ofString(body));
        if (headers.length > 0) {
            request.headers(headers);
        }
        return http.send(request.build(), BodyHandlers.ofString());
    }

    private static String token(String audience, Object access, Instant expires, RSAKey signer) throws JOSEException {
        return token(audience, access, expires, signer, null);
    }

    private static String token(String audience, Object access, Instant expires, RSAKey signer, String merchant)
            throws JOSEException {
        SignedJWT jwt = new SignedJWT(new JWSHeader.Builder(JWSAlgorithm.RS256).keyID("k1").build(),
                new JWTClaimsSet.Builder().issuer("http://issuer/realms/corridor").audience(audience).subject("s")
                        .claim("realm_access", access).claim("merchant_id", merchant).expirationTime(Date.from(expires)).build());
        jwt.sign(new RSASSASigner(signer));
        return "Bearer " + jwt.serialize();
    }

    private static String uniqueKey() {
        return "key-" + UUID.randomUUID();
    }

    @Test
    void passesCallsOnWithATraceAndWithoutForgedIdentity() throws Exception {
        var answer = call("GET", "/api/v1/routes?corridor=INR-EUR", null, "X-Api-Key", uniqueKey(), "X-Merchant-Id",
                "someone-else");
        assertThat(answer.statusCode()).isEqualTo(200);
        assertThat(SEEN).hasSize(1).first().asString().contains("merchant=null");
        String trace = answer.headers().firstValue("X-Trace-Id").orElseThrow();
        assertThat(trace).hasSize(32);
        assertThat(SEEN.getFirst()).as("the same trace goes on").contains(trace);
        assertThat(answer.headers().firstValue("Server")).isEmpty();
        assertThat(answer.headers().firstValue("Cache-Control")).contains("no-store");
    }

    @Test
    void callersWithoutCredentialsGetNoFurther() throws Exception {
        var answer = call("GET", "/api/v1/routes", null);
        assertThat(answer.statusCode()).isEqualTo(401);
        assertThat(answer.body()).contains("Missing credentials");
        assertThat(answer.headers().firstValue("Content-Type")).contains("application/problem+json");
        assertThat(call("GET", "/internal", null, "X-Api-Key", "k").statusCode()).isIn(401, 403);
        assertThat(call("DELETE", "/api/v1/payouts", null, "X-Api-Key", "k").statusCode()).isEqualTo(404);
        assertThat(SEEN).isEmpty();
    }

    /** A cloud load balancer has no key, and some of them only ask on the port that they send calls to. */
    @Test
    void aLoadBalancerCanAskOnThePublicPort() throws Exception {
        assertThat(call("GET", "/readyz", null).statusCode()).isEqualTo(200);
        assertThat(call("GET", "/livez", null).statusCode()).as("nobody needs this one").isIn(401, 403);
        assertThat(SEEN).isEmpty();
    }

    /** Otherwise a new caller waits behind the requests of everybody who is connected already. */
    @Test
    void aThreadOfItsOwnTakesNewConnections() throws Exception {
        assertThat(call("GET", "/api/v1/routes", null, "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(200);
        assertThat(Thread.getAllStackTraces().keySet()).extracting(Thread::getName)
                .anyMatch(name -> name.startsWith("accept-select"));
    }

    @Test
    void operatorPathsNeedAValidTokenWithTheRole() throws Exception {
        String path = "/api/v1/admin/payouts/held";
        Instant later = Instant.now().plusSeconds(300);
        Map<String, Object> operator = Map.of("roles", List.of("operator"));
        assertThat(call("GET", path, null, "Authorization", token("corridor-api", operator, later, KEY))
                .statusCode()).isEqualTo(200);
        RSAKey stranger = new RSAKeyGenerator(2048).keyID("k1").generate();
        for (String bad : List.of(token("another-api", operator, later, KEY),
                token("corridor-api", operator, Instant.now().minusSeconds(300), KEY),
                token("corridor-api", operator, later, stranger), "Bearer nonsense")) {
            var refused = call("GET", path, null, "Authorization", bad);
            assertThat(refused.statusCode()).isEqualTo(401);
            assertThat(refused.body()).contains("not valid");
        }
        for (Object access : new Object[] {Map.of("roles", List.of("viewer")), Map.of("roles", "operator"), "x"}) {
            var refused = call("GET", path, null, "Authorization", token("corridor-api", access, later, KEY));
            assertThat(refused.statusCode()).isEqualTo(403);
            assertThat(refused.body()).contains("role");
        }
        assertThat(call("GET", path, null, "X-Api-Key", "merchant-key").statusCode()).isEqualTo(401);
        assertThat(SEEN).hasSize(1);
    }

    @Test
    void payoutsAreLimitedPerCallerAndOthersAreNotAffected() throws Exception {
        String busy = uniqueKey();
        HttpRequest payout = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/api/v1/payouts"))
                .header("X-Api-Key", busy).POST(BodyPublishers.ofString("{}")).build();
        var answers = Stream.generate(() -> http.sendAsync(payout, BodyHandlers.ofString())).limit(60).toList();
        long refused = answers.stream().filter(answer -> answer.join().statusCode() == 429).count();
        assertThat(refused).as("60 at once, 20 are allowed and 10 more every second").isBetween(10L, 40L);
        assertThat(call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(200);
        assertThat(REDIS.execInContainer("redis-cli", "KEYS", "*").getStdout()).doesNotContain(busy);
    }

    /** A merchant can fetch any number of tokens; they all count for the same merchant. */
    @Test
    void aNewTokenIsNoNewLimit() throws Exception {
        REDIS.execInContainer("redis-cli", "FLUSHALL");
        Map<String, Object> role = Map.of("roles", List.of("merchant"));
        for (int i = 0; i < 3; i++) {
            String token = token("corridor-api", role, Instant.now().plusSeconds(300 + i), KEY, "merchant-1");
            assertThat(call("POST", "/api/v1/payouts", "{}", "Authorization", token).statusCode()).isEqualTo(200);
        }
        assertThat(buckets()).as("three tokens of one merchant").isEqualTo(1);
        String other = token("corridor-api", role, Instant.now().plusSeconds(300), KEY, "merchant-2");
        call("POST", "/api/v1/payouts", "{}", "Authorization", other);
        assertThat(buckets()).isEqualTo(2);
    }

    private static long buckets() throws Exception {
        String keys = REDIS.execInContainer("redis-cli", "KEYS", "*caller-*.tokens").getStdout();
        return keys.lines().filter(key -> key.contains("caller-")).count();
    }

    @Test
    void anAddressThatFloodsIsStoppedBeforeItsKeyIsLookedAt() throws Exception {
        AddressLimitFilter strict = new AddressLimitFilter(context, 1, 2, 1);
        var answers = new java.util.ArrayList<Object>();
        for (String address : List.of("10.1.1.1", "10.1.1.1", "10.1.1.1", "10.1.1.1", "10.2.2.2")) {
            MockServerWebExchange exchange = MockServerWebExchange.from(MockServerHttpRequest.get("/api/v1/routes")
                    .header("X-Forwarded-For", "6.6.6.6, " + address));
            strict.filter(exchange, next -> Mono.fromRunnable(() -> answers.add("passed " + address))).block();
            if (exchange.getResponse().getStatusCode() != null) {
                answers.add(exchange.getResponse().getStatusCode().value());
            }
        }
        assertThat(answers).startsWith("passed 10.1.1.1", "passed 10.1.1.1").contains(429)
                .endsWith("passed 10.2.2.2");
    }

    /** Google's load balancer adds the caller's address and then its own: two places to count back. */
    @Test
    void behindGooglesLoadBalancerTheCallerIsCounted() {
        AddressLimitFilter strict = new AddressLimitFilter(context, 1, 1, 2);
        var passed = new java.util.ArrayList<String>();
        for (String address : List.of("10.3.3.3", "10.4.4.4", "10.5.5.5")) {
            strict.filter(MockServerWebExchange.from(MockServerHttpRequest.get("/api/v1/routes")
                    .header("X-Forwarded-For", "6.6.6.6, " + address + ", 34.1.1.1")),
                    next -> Mono.fromRunnable(() -> passed.add(address))).block();
        }
        assertThat(passed).containsExactly("10.3.3.3", "10.4.4.4", "10.5.5.5");
    }

    @Test
    void bigBodiesAreRefused() throws Exception {
        assertThat(call("POST", "/api/v1/payouts", "x".repeat(70_000), "X-Api-Key", uniqueKey()).statusCode())
                .isEqualTo(413);
        assertThat(SEEN).isEmpty();
    }

    @Test
    void readsAreRetriedAndPayoutsNever() throws Exception {
        code = 503;
        assertThat(call("GET", "/api/v1/payouts/1", null, "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(503);
        assertThat(SEEN).hasSize(3);
        SEEN.clear();
        assertThat(call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(503);
        assertThat(SEEN).hasSize(1);
    }

    @Test
    void aSilentServiceGetsAPlannedAnswerAndThenARest() throws Exception {
        delay = 1500;
        var answer = call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey());
        assertThat(answer.statusCode()).isEqualTo(503);
        assertThat(answer.body()).contains("same Idempotency-Key");
        assertThat(answer.headers().firstValue("Retry-After")).contains("10");
        for (int i = 0; i < 9; i++) {
            call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey());
        }
        int asked = SEEN.size();
        long started = System.nanoTime();
        assertThat(call("GET", "/api/v1/payouts/1", null, "X-Api-Key", uniqueKey()).body()).contains("Try again");
        assertThat((System.nanoTime() - started) / 1_000_000).as("answers at once").isLessThan(500);
        assertThat(SEEN).hasSize(asked);
    }

    @Test
    void manyAtOnceAreServedAndTooManyDoNotOpenTheBreaker() throws Exception {
        delay = 400;
        var answers = Stream.generate(() -> http.sendAsync(HttpRequest.newBuilder(
                        URI.create("http://127.0.0.1:" + port + "/api/v1/payouts")).header("X-Api-Key", uniqueKey())
                        .POST(BodyPublishers.ofString("{}")).build(), BodyHandlers.ofString()))
                .limit(60).toList();
        var codes = answers.stream().map(answer -> answer.join().statusCode()).toList();
        assertThat(codes).as("60 fit").hasSize(60).containsOnly(200);

        // Every place is taken here by hand, so that it does not depend on the machine's speed who is in at once.
        var places = bulkheads.bulkhead("payout-api");
        for (int i = 0; i < 60; i++) assertThat(places.tryAcquirePermission()).isTrue();
        try {
            for (int i = 0; i < 12; i++) {
                assertThat(call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey()).statusCode())
                        .as("the rest is told to come back").isEqualTo(503);
            }
        } finally {
            for (int i = 0; i < 60; i++) places.releasePermission();
        }
        assertThat(breakers.circuitBreaker("payout-api").getState().name()).isEqualTo("CLOSED");
        assertThat(call("POST", "/api/v1/payouts", "{}", "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(200);
    }

    @Test
    void withoutRedisCallsPassAndTheAlertMetricDrops() throws Exception {
        REDIS.getDockerClient().pauseContainerCmd(REDIS.getContainerId()).exec();
        try {
            assertThat(call("GET", "/api/v1/routes", null, "X-Api-Key", uniqueKey()).statusCode()).isEqualTo(200);
            waitForLimiter(0);
        } finally {
            REDIS.getDockerClient().unpauseContainerCmd(REDIS.getContainerId()).exec();
        }
        waitForLimiter(1);
    }

    private void waitForLimiter(int value) throws InterruptedException {
        for (int i = 0; i < 100 && meters.get("gateway.rate.limiter.up").gauge().value() != value; i++) {
            Thread.sleep(100);
        }
        assertThat(meters.get("gateway.rate.limiter.up").gauge().value()).isEqualTo(value);
    }

    @Test
    void metricsAndLogsLeaveThroughTheirOwnDoors() throws Exception {
        assertThat(call("GET", "/actuator/prometheus", null).statusCode()).as("not on the public port").isEqualTo(404);
        call("GET", "/api/v1/routes", null, "X-Api-Key", uniqueKey());
        var metrics = http.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + managementPort
                + "/actuator/prometheus")).build(), BodyHandlers.ofString());
        assertThat(metrics.body()).contains("gateway_rate_limiter_up").contains("resilience4j_circuitbreaker_state");
        assertThat(logExport.isRunning()).isTrue();
        org.slf4j.LoggerFactory.getLogger("test").warn("a line for the collector");
        for (int i = 0; i < 50 && LOGS.stream().noneMatch(l -> l.contains("a line for the collector")); i++) {
            Thread.sleep(100);
        }
        assertThat(LOGS).anyMatch(l -> l.contains("a line for the collector"));
    }
}
