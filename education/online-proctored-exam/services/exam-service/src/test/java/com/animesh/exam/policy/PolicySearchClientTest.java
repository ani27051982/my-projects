// Author: Animesh Kumar Dubey
package com.animesh.exam.policy;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

import com.animesh.exam.domain.ApiExceptions.Unavailable;
import com.sun.net.httpserver.HttpServer;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreaker.State;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.stream.IntStream;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.web.client.RestClient;

class PolicySearchClientTest {
    private final AtomicInteger calls = new AtomicInteger();
    private final CountDownLatch slow = new CountDownLatch(1);
    private final CircuitBreakerRegistry breakers = CircuitBreakerRegistry.ofDefaults();
    private volatile int status = 200;
    private volatile boolean waits;
    private HttpServer server;
    private PolicySearchClient client;

    @BeforeEach
    void start() throws Exception {
        server = HttpServer.create(new InetSocketAddress("localhost", 0), 0);
        server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        server.createContext("/", exchange -> {
            calls.incrementAndGet();
            if (waits) awaitRelease();
            byte[] body = "{\"passages\": []}".getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(status, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        });
        server.start();
        client = new PolicySearchClient(RestClient.builder(), breakers, BulkheadRegistry.ofDefaults(),
                "http://localhost:" + server.getAddress().getPort(), Duration.ofMillis(300));
    }

    @AfterEach
    void stop() { server.stop(0); }

    @Test
    void stopsAskingABrokenServiceAndComesBackByItself() {
        status = 500;
        IntStream.range(0, 14).forEach(n -> assertThatThrownBy(() -> client.search("t", "q")).isInstanceOf(Unavailable.class));
        assertThat(calls).as("the last four were answered without a call").hasValue(10);

        status = 200;
        await().atMost(Duration.ofSeconds(5)).until(() -> breaker() == State.HALF_OPEN);
        IntStream.range(0, 3).forEach(n -> assertThat(client.search("t", "q").passages()).isEmpty());
        assertThat(breaker()).isEqualTo(State.CLOSED);
    }

    @Test
    void aSlowServiceHoldsAtMostFiveRequests() {
        waits = true;
        try (var threads = Executors.newVirtualThreadPerTaskExecutor()) {
            List<CompletableFuture<PolicySearchClient.Passages>> waiting = IntStream.range(0, 5)
                    .mapToObj(n -> CompletableFuture.supplyAsync(() -> client.search("t", "q"), threads)).toList();
            await().atMost(Duration.ofSeconds(2)).untilAtomic(calls, org.hamcrest.Matchers.is(5));
            assertThatThrownBy(() -> client.search("t", "q")).isInstanceOf(Unavailable.class);
            slow.countDown();
            assertThat(waiting).allSatisfy(answer -> assertThat(answer.join().passages()).isEmpty());
        }
        assertThat(breaker()).as("a full bulkhead is not a failure of the service").isEqualTo(State.CLOSED);
    }

    private State breaker() { return breakers.circuitBreaker(PolicySearchClient.BREAKER).getState(); }

    private void awaitRelease() {
        try {
            slow.await();
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
        }
    }
}
