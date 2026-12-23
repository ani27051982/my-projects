// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.payments.security.ApiKeyFilter;
import com.animesh.payments.security.SecurityTestAccess;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.sql.SQLException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

/**
 * What every integration test needs: a real PostgreSQL with one database per test class, a stub route
 * policy over HTTP and the running application behind MockMvc.
 */
public abstract class PlatformTest {
    protected static final ObjectMapper JSON = JsonMapper.builder().build();
    private static final EmbeddedPostgres POSTGRES = startPostgres();
    protected static final HttpServer POLICY = startPolicy();
    protected static volatile boolean policyDown;
    protected static final List<JsonNode> ROUTE_CALLS = new ArrayList<>();

    @Autowired
    protected WebApplicationContext context;
    @Autowired
    private ApiKeyFilter apiKeyFilter;
    protected MockMvc mvc;

    private static EmbeddedPostgres startPostgres() {
        try {
            return EmbeddedPostgres.start();
        } catch (IOException error) {
            throw new IllegalStateException("Embedded PostgreSQL did not start", error);
        }
    }

    /** Picks the first allowed route that was not tried yet, like a deterministic policy. */
    private static HttpServer startPolicy() {
        try {
            HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
            server.createContext("/v1/route", exchange -> {
                if (policyDown) {
                    respond(exchange, 503, "{}");
                    return;
                }
                JsonNode body = JSON.readTree(exchange.getRequestBody().readAllBytes());
                synchronized (ROUTE_CALLS) {
                    ROUTE_CALLS.add(body);
                }
                List<String> exclude = new ArrayList<>();
                body.get("exclude").forEach(node -> exclude.add(node.asString()));
                Map<String, Double> propensities = new LinkedHashMap<>();
                String chosen = null;
                for (JsonNode candidate : body.get("candidates")) {
                    String id = candidate.get("route_id").asString();
                    if (!exclude.contains(id) && chosen == null) {
                        chosen = id;
                    }
                }
                if (chosen == null) {
                    respond(exchange, 409, "{\"detail\":\"no allowed route is available\"}");
                    return;
                }
                for (JsonNode candidate : body.get("candidates")) {
                    String id = candidate.get("route_id").asString();
                    if (!exclude.contains(id)) {
                        propensities.put(id, id.equals(chosen) ? 0.9 : 0.1);
                    }
                }
                Map<String, Object> answer = Map.of("route_id", chosen, "propensities", propensities,
                        "policy_version", "stub-v1", "mode", "bandit", "explored", false);
                respond(exchange, 200, JSON.writeValueAsString(answer));
            });
            server.createContext("/v1/outcomes", exchange -> {
                JsonNode body = JSON.readTree(exchange.getRequestBody().readAllBytes());
                boolean ok = body.get("success").asBoolean();
                String text = body.get("reason_text").isNull() ? "" : body.get("reason_text").asString();
                String reason = text.toLowerCase().contains("closed")
                        ? "{\"iso_code\":\"AC04\",\"confidence\":0.35,\"source\":\"embedding\",\"needs_review\":true}"
                        : "{\"iso_code\":\"TM01\",\"confidence\":0.7,\"source\":\"rules\",\"needs_review\":false}";
                respond(exchange, 200, ok ? "{\"health\":{}}" : "{\"health\":{},\"reason\":" + reason + "}");
            });
            server.createContext("/v1/admin/", exchange -> {
                String path = exchange.getRequestURI().getPath();
                respond(exchange, 200, path.endsWith("kill-switch") ? "{\"kill_switch\":true}"
                        : "{\"mode\":\"shadow\",\"canary_percent\":0}");
            });
            server.start();
            return server;
        } catch (IOException error) {
            throw new IllegalStateException(error);
        }
    }

    protected static void respond(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    /** Each test class calls this from its own @DynamicPropertySource method, with its own database. */
    protected static void platform(DynamicPropertyRegistry registry, String database) {
        try (var connection = POSTGRES.getPostgresDatabase().getConnection();
                var statement = connection.createStatement()) {
            statement.execute("CREATE DATABASE " + database);
        } catch (SQLException error) {
            throw new IllegalStateException(error);
        }
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl("postgres", database));
        registry.add("spring.datasource.username", () -> "postgres");
        registry.add("spring.datasource.password", () -> "postgres");
        registry.add("corridor.policy.base-url", () -> "http://127.0.0.1:" + POLICY.getAddress().getPort());
        registry.add("corridor.security.api-keys.it-key", () -> "merchant-it");
        registry.add("corridor.security.api-keys.other-key", () -> "merchant-other");
        registry.add("corridor.webhooks.allow-http", () -> "true");
        registry.add("corridor.webhooks.merchant-secrets.merchant-it", () -> "merchant-it-secret");
        registry.add("corridor.outbox.scheduler-enabled", () -> "false");
        registry.add("corridor.saga.scheduler-enabled", () -> "false");
        registry.add("corridor.events.enabled", () -> "true");
    }

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).addFilters(apiKeyFilter).build();
        policyDown = false;
    }

    protected static String body(String amount, String account, String purpose, String name) {
        return "{\"amount\":" + amount + ",\"sourceCurrency\":\"INR\",\"targetCurrency\":\"EUR\","
                + (purpose == null ? "" : "\"purpose\":\"" + purpose + "\",")
                + "\"beneficiaryName\":\"" + name + "\",\"beneficiaryAccount\":\"" + account + "\"}";
    }

    protected ResultActions create(String key, String idem, String json) throws Exception {
        var request = post("/api/v1/payouts").contentType(MediaType.APPLICATION_JSON).content(json);
        if (key != null) {
            request.header("X-Api-Key", key);
        }
        if (idem != null) {
            request.header("Idempotency-Key", idem);
        }
        return mvc.perform(request);
    }

    protected static String id(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString()).get("id").asString();
    }

    protected static RequestPostProcessor operator(String... roles) {
        return jwt().jwt(j -> j.subject("ops-anna").claim("realm_access", Map.of("roles", List.of(roles))))
                .authorities(SecurityTestAccess::authorities);
    }

    /** Reads a payout until it reaches the status, or fails after 20 seconds. */
    protected JsonNode waitFor(String id, String status) throws Exception {
        JsonNode payout = null;
        for (int i = 0; i < 200; i++) {
            payout = JSON.readTree(mvc.perform(get("/api/v1/payouts/" + id).header("X-Api-Key", "it-key"))
                    .andReturn().getResponse().getContentAsString());
            if (payout.get("status").asString().equals(status)) {
                return payout;
            }
            Thread.sleep(100);
        }
        throw new AssertionError("Payout stayed " + payout);
    }
}
