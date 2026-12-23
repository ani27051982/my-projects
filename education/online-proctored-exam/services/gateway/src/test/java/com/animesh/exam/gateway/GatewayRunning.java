// Author: Animesh Kumar Dubey
package com.animesh.exam.gateway;

import com.nimbusds.jose.JOSEException;
import com.nimbusds.jose.jwk.JWKSet;
import com.nimbusds.jose.jwk.RSAKey;
import com.nimbusds.jose.jwk.gen.RSAKeyGenerator;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpRequest.BodyPublishers;
import java.net.http.HttpResponse;
import java.net.http.HttpResponse.BodyHandlers;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.SpringBootTest.WebEnvironment;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/** The gateway as it runs, with real HTTP on both sides. One stub plays the exam service, the web app and the collector. */
@SpringBootTest(webEnvironment = WebEnvironment.RANDOM_PORT, properties = {"management.server.port=0",
        "spring.cloud.gateway.server.webflux.httpclient.response-timeout=700ms",
        "management.logging.export.otlp.enabled=true", "management.tracing.export.enabled=true",
        "management.opentelemetry.logging.export.schedule-delay=PT0.2S"})
abstract class GatewayRunning {
    static final RSAKey KEY = key();
    static final List<String> SEEN = new CopyOnWriteArrayList<>();
    static final List<String> LOGS = new CopyOnWriteArrayList<>();
    private static final HttpServer STUB = startStub();
    static volatile long delay;
    final HttpClient http = HttpClient.newHttpClient();
    @Value("${local.server.port}") int port;
    @Value("${local.management.port}") int managementPort;

    static RSAKey key() {
        try {
            return new RSAKeyGenerator(2048).keyID("k1").generate();
        } catch (JOSEException error) {
            throw new IllegalStateException(error);
        }
    }

    private static HttpServer startStub() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.setExecutor(Executors.newVirtualThreadPerTaskExecutor());
            server.createContext("/certs", exchange -> answer(exchange, new JWKSet(KEY.toPublicJWK()).toString()));
            server.createContext("/v1/traces", exchange -> answer(exchange, "{}"));
            server.createContext("/v1/logs", exchange -> {
                LOGS.add(new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8));
                answer(exchange, "{}");
            });
            server.createContext("/", exchange -> answer(exchange, "the web app"));
            server.createContext("/v1/", exchange -> {
                var headers = exchange.getRequestHeaders();
                SEEN.add(exchange.getRequestMethod() + " " + exchange.getRequestURI() + " user=" + headers.getFirst("X-User-ID")
                        + " trace=" + headers.getFirst("traceparent"));
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException stopped) {
                    Thread.currentThread().interrupt();
                }
                answer(exchange, "{\"ok\":true}");
            });
            server.start();
            return server;
        } catch (IOException error) {
            throw new IllegalStateException(error);
        }
    }

    private static void answer(HttpExchange exchange, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Server", "secret-version");
        exchange.sendResponseHeaders(200, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    static String stub() { return "http://127.0.0.1:" + STUB.getAddress().getPort(); }

    @DynamicPropertySource
    static void addresses(DynamicPropertyRegistry registry) {
        registry.add("EXAM_API_URL", GatewayRunning::stub);
        registry.add("WEB_URL", GatewayRunning::stub);
        registry.add("OIDC_ISSUER_URI", () -> "http://issuer/realms/exam");
        registry.add("OIDC_JWK_SET_URI", () -> stub() + "/certs");
        registry.add("OTEL_EXPORTER_OTLP_ENDPOINT", GatewayRunning::stub);
    }

    @BeforeEach
    void reset() {
        SEEN.clear();
        delay = 0;
    }

    HttpResponse<String> call(String method, String path, String body, String... headers) throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + path))
                .method(method, body == null ? BodyPublishers.noBody() : BodyPublishers.ofString(body));
        if (headers.length > 0) request.headers(headers);
        return http.send(request.build(), BodyHandlers.ofString());
    }
}
