// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.animesh.payments.config.HttpClientConfig;
import com.animesh.payments.outbox.ChannelSender.PostponedException;
import com.animesh.payments.outbox.OutboxEvent;
import com.animesh.payments.outbox.OutboxEvent.Channel;
import com.animesh.payments.webhook.WebhookProperties;
import com.animesh.payments.webhook.WebhookSender;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpServer;
import io.github.resilience4j.bulkhead.BulkheadRegistry;
import io.github.resilience4j.circuitbreaker.CircuitBreakerRegistry;
import java.net.InetSocketAddress;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

class WebhookSenderTest {
    private HttpServer merchant;
    private String url;
    private volatile int code = 204;
    private volatile CountDownLatch leave = new CountDownLatch(0);
    private final CountDownLatch inside = new CountDownLatch(1);
    private final List<Headers> received = new CopyOnWriteArrayList<>();

    @BeforeEach
    void start() throws Exception {
        merchant = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        merchant.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
        merchant.createContext("/", exchange -> {
            received.add(exchange.getRequestHeaders());
            inside.countDown();
            try {
                leave.await();
            } catch (InterruptedException stopped) {
                Thread.currentThread().interrupt();
            }
            if (code == 302) {
                exchange.getResponseHeaders().add("Location", "/internal");
            }
            exchange.sendResponseHeaders(code, -1);
            exchange.close();
        });
        merchant.start();
        url = "http://127.0.0.1:" + merchant.getAddress().getPort() + "/hooks";
    }

    @AfterEach
    void stop() {
        merchant.stop(0);
    }

    private static WebhookSender sender(String secret, int perHost) {
        return sender(secret, perHost, true);
    }

    private static WebhookSender sender(String secret, int perHost, boolean local) {
        WebhookProperties settings = new WebhookProperties(secret, null, null, local, 0, null, Duration.ofSeconds(2),
                perHost, Duration.ofMillis(300));
        RestClient http = ReflectionTestUtils.invokeMethod(new HttpClientConfig(), "webhookRestClient",
                RestClient.builder(), settings);
        return new WebhookSender(http, settings, CircuitBreakerRegistry.ofDefaults(), BulkheadRegistry.ofDefaults(),
                Clock.systemUTC());
    }

    private OutboxEvent event(String target) {
        return new OutboxEvent(UUID.randomUUID(), UUID.randomUUID(), "m", Channel.WEBHOOK, target, "k",
                "payout.finished", "{}", Instant.EPOCH);
    }

    @Test
    void deliversWithAnIdAndASignature() {
        OutboxEvent event = event(url);
        sender("secret", 0).send(event);
        sender("", 0).send(event);
        sender(null, 0).send(event);
        assertThat(received.get(0).getFirst("X-Corridor-Delivery")).isEqualTo(event.getId().toString());
        assertThat(received.get(0).getFirst("X-Corridor-Signature")).matches("t=\\d+,v1=[0-9a-f]{64}");
        assertThat(received.get(1).containsKey("X-Corridor-Signature")).isFalse();
        assertThat(received.get(2).containsKey("X-Corridor-Signature")).isFalse();
    }

    @Test
    void aRedirectIsNotFollowedAndNotADelivery() {
        code = 302;
        assertThatThrownBy(() -> sender("s", 0).send(event(url))).hasMessageContaining("302");
        assertThat(received).hasSize(1);
    }

    @Test
    void hostsInsideOurNetworkAreRefusedWhenTheirAddressIsKnown() {
        WebhookSender sender = sender("s", 0, false);
        String port = url.replaceAll(".*:(\\d+)/.*", "$1");
        for (String inside : List.of("localhost", "2130706433", "127.0.0.1", "10.1.2.3", "100.64.0.1",
                "169.254.169.254", "[fd00::1]", "[::1]")) {
            assertThatThrownBy(() -> sender.send(event("http://" + inside + ":" + port + "/hooks")))
                    .as(inside).hasMessageContaining("not a public address");
        }
        assertThat(received).isEmpty();
        assertThatThrownBy(() -> sender.send(event("https://nobody.invalid/hooks")))
                .isInstanceOf(RestClientException.class);
    }

    @Test
    void fiveFailuresInARowPauseOnlyThatReceiver() throws Exception {
        WebhookSender sender = sender("s", 0);
        code = 500;
        for (int i = 0; i < 5; i++) {
            assertThatThrownBy(() -> sender.send(event(url))).isInstanceOf(RestClientException.class);
        }
        assertThatThrownBy(() -> sender.send(event(url))).isInstanceOf(PostponedException.class)
                .hasMessageContaining("paused")
                .extracting(e -> ((PostponedException) e).getWait()).isEqualTo(Duration.ofMillis(300));
        assertThat(received).hasSize(5);
        code = 204;
        sender.send(event(url.replace("127.0.0.1", "localhost"))); // another receiver
        Thread.sleep(350);
        sender.send(event(url));
        assertThat(received).hasSize(7);
    }

    @Test
    void aBusyReceiverIsLeftForLater() throws Exception {
        WebhookSender sender = sender("s", 1);
        leave = new CountDownLatch(1);
        var first = CompletableFuture.runAsync(() -> sender.send(event(url)));
        inside.await();
        assertThatThrownBy(() -> sender.send(event(url))).hasMessage("Receiver busy");
        leave.countDown();
        first.get();
    }
}
