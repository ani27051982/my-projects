// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.payments.security.ApiKeyFilter;
import com.animesh.payments.webhook.WebhookDelivery;
import com.animesh.payments.webhook.WebhookDeliveryRepository;
import com.animesh.payments.webhook.WebhookService;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;
import tools.jackson.databind.json.JsonMapper;

/**
 * Starts the whole application against a real PostgreSQL and a stub route-policy HTTP server, so
 * Flyway, JPA, the RestClient wiring, the API-key filter and the cascade all run together.
 */
@SpringBootTest(properties = {"corridor.security.api-keys.it-key=merchant-it",
        "corridor.security.api-keys.other-key=merchant-other", "corridor.policy.admin-token=it-admin",
        "corridor.webhooks.allow-http=true", "corridor.webhooks.scheduler-enabled=false",
        "corridor.webhooks.merchant-secrets.merchant-it=merchant-it-secret"})
class ApplicationIntegrationTest {
    private static final ObjectMapper JSON = JsonMapper.builder().build();
    private static final EmbeddedPostgres POSTGRES = startPostgres();
    private static final HttpServer POLICY = startPolicy();
    private static volatile boolean policyDown;
    private static final List<JsonNode> ROUTE_CALLS = new ArrayList<>();

    @Autowired
    private WebApplicationContext context;
    @Autowired
    private ApiKeyFilter apiKeyFilter;
    @Autowired
    private WebhookService webhooks;
    @Autowired
    private WebhookDeliveryRepository deliveries;
    private MockMvc mvc;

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
                if (!"it-admin".equals(exchange.getRequestHeaders().getFirst("X-Admin-Token"))) {
                    respond(exchange, 401, "{}");
                    return;
                }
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

    private static void respond(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().add("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl("postgres", "postgres"));
        registry.add("spring.datasource.username", () -> "postgres");
        registry.add("spring.datasource.password", () -> "postgres");
        registry.add("corridor.policy.base-url", () -> "http://127.0.0.1:" + POLICY.getAddress().getPort());
    }

    @AfterAll
    static void stop() throws IOException {
        POLICY.stop(0);
        POSTGRES.close();
    }

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).addFilters(apiKeyFilter).build();
        policyDown = false;
    }

    private static String body(String amount, String account, String purpose, String name) {
        return "{\"amount\":" + amount + ",\"sourceCurrency\":\"INR\",\"targetCurrency\":\"EUR\","
                + (purpose == null ? "" : "\"purpose\":\"" + purpose + "\",")
                + "\"beneficiaryName\":\"" + name + "\",\"beneficiaryAccount\":\"" + account + "\"}";
    }

    private ResultActions create(String key, String idem, String json) throws Exception {
        var request = post("/api/v1/payouts").contentType(MediaType.APPLICATION_JSON).content(json);
        if (key != null) {
            request.header("X-Api-Key", key);
        }
        if (idem != null) {
            request.header("Idempotency-Key", idem);
        }
        return mvc.perform(request);
    }

    private static String id(ResultActions result) throws Exception {
        return JSON.readTree(result.andReturn().getResponse().getContentAsString()).get("id").asString();
    }

    @Test
    void payoutSettlesAndIsIdempotent() throws Exception {
        String json = body("2500.00", "DE89370400440532013000", "FAMILY", "Asha Rao");
        ResultActions first = create("it-key", "idem-settle-1", json)
                .andExpect(status().isCreated())
                .andExpect(header().exists("Location"))
                .andExpect(jsonPath("$.corridor").value("INR-EUR"))
                .andExpect(jsonPath("$.beneficiaryAccount").value("****3000"))
                .andExpect(jsonPath("$.decisions[0].policyVersion").value("stub-v1"));
        String status = JSON.readTree(first.andReturn().getResponse().getContentAsString())
                .get("status").asString();
        assertThat(status).isIn("COMPLETED", "FAILED");
        String id = id(first);

        create("it-key", "idem-settle-1", json)
                .andExpect(status().isOk())
                .andExpect(header().string("Idempotent-Replayed", "true"))
                .andExpect(jsonPath("$.id").value(id));
        create("it-key", "idem-settle-1", body("99.00", "DE89370400440532013000", "FAMILY", "Asha Rao"))
                .andExpect(status().isConflict());

        mvc.perform(get("/api/v1/payouts/" + id).header("X-Api-Key", "it-key"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.id").value(id));
        mvc.perform(get("/api/v1/payouts/" + id).header("X-Api-Key", "other-key"))
                .andExpect(status().isNotFound());
        mvc.perform(get("/api/v1/payouts/" + UUID.randomUUID()).header("X-Api-Key", "it-key"))
                .andExpect(status().isNotFound());

        JsonNode call;
        synchronized (ROUTE_CALLS) {
            call = ROUTE_CALLS.get(ROUTE_CALLS.size() - 1);
        }
        assertThat(call.get("context").get("corridor").asString()).isEqualTo("INR-EUR");
        assertThat(call.get("candidates")).hasSize(3);
    }

    @Test
    void softFailureCascadesToTheNextRoute() throws Exception {
        create("it-key", "idem-soft-0001", body("800", "TEST-SOFT-FIRST-1", "FAMILY", "Ravi Kumar"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.attempts[0].status").value("SOFT_FAILED"))
                .andExpect(jsonPath("$.attempts[0].isoReason").value("TM01"))
                .andExpect(jsonPath("$.attempts[1].attemptNo").value(2))
                // The simulated partners also fail at random, so a third attempt is possible.
                .andExpect(jsonPath("$.decisions.length()").value(org.hamcrest.Matchers.greaterThanOrEqualTo(2)));
    }

    @Test
    void hardFailureStopsAtOnce() throws Exception {
        create("it-key", "idem-hard-0001", body("800", "TEST-CLOSED-7", "FAMILY", "Ravi Kumar"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("FAILED"))
                .andExpect(jsonPath("$.attempts.length()").value(1))
                .andExpect(jsonPath("$.failureReason").value(org.hamcrest.Matchers.containsString("closed")));
    }

    @Test
    void complianceRejectsBeforeRouting() throws Exception {
        create("it-key", "idem-sanction-1", body("800", "ACC1", "FAMILY", "Blocked Test Person"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("REJECTED"))
                .andExpect(jsonPath("$.attempts.length()").value(0));
        create("it-key", "idem-purpose-1", body("20000", "ACC1", null, "Asha Rao"))
                .andExpect(jsonPath("$.status").value("REJECTED"))
                .andExpect(jsonPath("$.failureReason").value("A purpose code is required above 10000"));
    }

    @Test
    void policyOutageFallsBackToTheStaticRule() throws Exception {
        policyDown = true;
        create("it-key", "idem-fallback-1", body("1500", "ACC-12345", "TRADE", "Asha Rao"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.decisions[0].policyVersion").value("rules-fallback"))
                .andExpect(jsonPath("$.decisions[0].chosenRoute").value("summit-sepa"));
    }

    @Test
    void amountAboveEveryRouteLimitFailsWithoutAttempts() throws Exception {
        String json = "{\"amount\":240000,\"sourceCurrency\":\"INR\",\"targetCurrency\":\"SGD\","
                + "\"purpose\":\"TRADE\",\"beneficiaryName\":\"Asha Rao\",\"beneficiaryAccount\":\"SG1\"}";
        create("it-key", "idem-limit-001", json)
                .andExpect(jsonPath("$.status").value("REJECTED"));
        String usd = "{\"amount\":249000,\"sourceCurrency\":\"INR\",\"targetCurrency\":\"USD\","
                + "\"purpose\":\"TRADE\",\"beneficiaryName\":\"Asha Rao\",\"beneficiaryAccount\":\"US1\"}";
        create("it-key", "idem-limit-002", usd).andExpect(status().isCreated());
    }

    @Test
    void securityAndValidation() throws Exception {
        String json = body("100", "ACC1", "FAMILY", "Asha Rao");
        create(null, "idem-nokey-01", json).andExpect(status().isUnauthorized());
        create("wrong", "idem-nokey-01", json).andExpect(status().isUnauthorized());
        create("", "idem-nokey-01", json).andExpect(status().isUnauthorized());
        create("it-key", null, json).andExpect(status().isBadRequest());
        create("it-key", "short", json).andExpect(status().isBadRequest());
        create("it-key", "idem-invalid-1", body("-5", "ACC1", "FAMILY", "Asha Rao"))
                .andExpect(status().isBadRequest());
        create("it-key", "idem-invalid-2", body("5", "bad account!", "FAMILY", "Asha Rao"))
                .andExpect(status().isBadRequest());
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
    }

    @Test
    void routesEndpointListsAllowedRoutes() throws Exception {
        mvc.perform(get("/api/v1/routes").param("corridor", "INR-EUR").param("amount", "500")
                        .header("X-Api-Key", "it-key"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(3))
                .andExpect(jsonPath("$[0].routeId").value("atlas-swift"));
        mvc.perform(get("/api/v1/routes").param("corridor", "INR-EUR").param("amount", "200000")
                        .header("X-Api-Key", "it-key"))
                .andExpect(jsonPath("$.length()").value(2));
    }

    private static org.springframework.test.web.servlet.request.RequestPostProcessor operator(String... roles) {
        return jwt().jwt(j -> j.subject("ops-anna").claim("realm_access", Map.of("roles", List.of(roles))))
                .authorities(com.animesh.payments.security.SecurityTestAccess::authorities);
    }

    @Test
    void uncertainReasonsGoToTheReviewQueue() throws Exception {
        String id = id(create("it-key", "idem-review-01", body("700", "TEST-CLOSED-9", "FAMILY", "Ravi Kumar"))
                .andExpect(jsonPath("$.attempts[0].isoReason").value("AC04")));
        mvc.perform(get("/api/v1/admin/reason-reviews")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/admin/reason-reviews").with(operator("viewer"))).andExpect(status().isForbidden());
        String reviews = mvc.perform(get("/api/v1/admin/reason-reviews").with(operator("operator")))
                .andExpect(status().isOk()).andReturn().getResponse().getContentAsString();
        JsonNode review = null;
        for (JsonNode r : JSON.readTree(reviews)) {
            if (r.get("payoutId").asString().equals(id)) {
                review = r;
            }
        }
        assertThat(review).isNotNull();
        assertThat(review.get("suggestedCode").asString()).isEqualTo("AC04");
        assertThat(review.get("source").asString()).isEqualTo("embedding");
        String reviewId = review.get("id").asString();
        mvc.perform(post("/api/v1/admin/reason-reviews/" + reviewId + "/resolve").with(operator("operator"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"isoCode\":\"ZZZZ\"}"))
                .andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/admin/reason-reviews/" + reviewId + "/resolve").with(operator("operator"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"isoCode\":\"AC06\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("RESOLVED"))
                .andExpect(jsonPath("$.resolvedBy").value("ops-anna"));
        mvc.perform(post("/api/v1/admin/reason-reviews/" + reviewId + "/resolve").with(operator("operator"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"isoCode\":\"AC06\"}"))
                .andExpect(status().isConflict());
        mvc.perform(post("/api/v1/admin/reason-reviews/" + UUID.randomUUID() + "/resolve")
                        .with(operator("operator")).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"isoCode\":\"AC06\"}"))
                .andExpect(status().isNotFound());
        mvc.perform(get("/api/v1/payouts/" + id).header("X-Api-Key", "it-key"))
                .andExpect(jsonPath("$.attempts[0].isoReason").value("AC06"));
    }

    @Test
    void operatorsControlRoutingThroughTheAdminApi() throws Exception {
        mvc.perform(post("/api/v1/admin/routing/kill-switch").param("enabled", "true").with(operator("operator")))
                .andExpect(status().isOk()).andExpect(jsonPath("$.kill_switch").value(true));
        mvc.perform(get("/api/v1/admin/routing/rollout").with(operator("operator")))
                .andExpect(jsonPath("$.mode").value("shadow"));
        mvc.perform(post("/api/v1/admin/routing/rollout").with(operator("operator"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"mode\":\"shadow\",\"canaryPercent\":0}"))
                .andExpect(status().isOk());
        mvc.perform(post("/api/v1/admin/routing/rollout").with(operator("operator"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"mode\":\"blue\",\"canaryPercent\":0}"))
                .andExpect(status().isBadRequest());
        POLICY.removeContext("/v1/admin/");
        try {
            mvc.perform(get("/api/v1/admin/routing/rollout").with(operator("operator")))
                    .andExpect(status().isBadGateway());
        } finally {
            POLICY.createContext("/v1/admin/", exchange -> respond(exchange, 200, "{\"mode\":\"shadow\"}"));
        }
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk());
        mvc.perform(get("/actuator/env")).andExpect(status().isUnauthorized());
    }

    @Test
    void finishedPayoutsSendSignedWebhooks() throws Exception {
        List<String[]> received = new ArrayList<>();
        int[] failFirst = {1};
        HttpServer merchant = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        merchant.createContext("/hooks", exchange -> {
            synchronized (received) {
                received.add(new String[] {exchange.getRequestHeaders().getFirst("X-Corridor-Signature"),
                        new String(exchange.getRequestBody().readAllBytes(), StandardCharsets.UTF_8)});
            }
            int code = failFirst[0]-- > 0 ? 500 : 204;
            exchange.sendResponseHeaders(code, -1);
            exchange.close();
        });
        merchant.start();
        try {
            String url = "http://127.0.0.1:" + merchant.getAddress().getPort() + "/hooks";
            String json = body("900", "DE89370400440532013000", "FAMILY", "Asha Rao")
                    .replace("}", ",\"callbackUrl\":\"" + url + "\"}");
            String id = id(create("it-key", "idem-webhook-1", json).andExpect(status().isCreated()));
            assertThat(webhooks.dispatchDue()).isGreaterThanOrEqualTo(1);
            WebhookDelivery first = webhooks.forPayout(UUID.fromString(id)).get(0);
            assertThat(first.getStatus()).isEqualTo(WebhookDelivery.PENDING);
            assertThat(first.getAttempts()).isEqualTo(1);
            assertThat(first.getLastError()).isNotBlank();

            String id2 = id(create("it-key", "idem-webhook-2",
                    body("901", "DE89370400440532013000", "FAMILY", "Asha Rao")
                            .replace("}", ",\"callbackUrl\":\"" + url + "\"}")));
            webhooks.dispatchDue();
            WebhookDelivery second = webhooks.forPayout(UUID.fromString(id2)).get(0);
            assertThat(second.getStatus()).isEqualTo(WebhookDelivery.DELIVERED);
            String[] last = received.get(received.size() - 1);
            String timestamp = last[0].substring(2, last[0].indexOf(','));
            assertThat(last[0]).endsWith("v1=" + WebhookService.sign("merchant-it-secret", Long.parseLong(timestamp),
                    last[1]));
            assertThat(last[1]).contains("\"status\"").contains(id2).doesNotContain("Asha");
            assertThat(deliveries.count()).isGreaterThanOrEqualTo(2);

            create("it-key", "idem-webhook-3", body("5", "ACC1", "FAMILY", "Asha Rao")
                    .replace("}", ",\"callbackUrl\":\"ftp://example.com/x\"}"))
                    .andExpect(status().isBadRequest());
        } finally {
            merchant.stop(0);
        }
    }
}
