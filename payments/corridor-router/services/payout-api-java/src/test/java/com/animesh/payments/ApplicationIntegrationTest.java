// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.payments.outbox.OutboxEvent;
import com.animesh.payments.outbox.OutboxRelay;
import com.animesh.payments.outbox.OutboxRepository;
import com.animesh.payments.webhook.WebhookService;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.web.client.RestClient;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.ResultActions;
import tools.jackson.databind.JsonNode;

/** The merchant and operator APIs, from HTTP to the database, with simulated partners. */
@SpringBootTest
class ApplicationIntegrationTest extends PlatformTest {
    @Autowired
    private OutboxRelay relay;
    @Autowired
    private OutboxRepository outbox;

    @DynamicPropertySource
    static void properties(DynamicPropertyRegistry registry) {
        platform(registry, "api_it");
        // Kafka is off here, so that every event left in the outbox is a webhook.
        registry.add("corridor.events.enabled", () -> "false");
    }

    private OutboxEvent webhookOf(String payoutId) {
        return outbox.findByAggregateIdOrderByCreatedAt(UUID.fromString(payoutId)).getFirst();
    }

    @Test
    void payoutSettlesAndIsIdempotent() throws Exception {
        String json = body("2500.00", "DE89370400440532013000", "FAMILY", "Asha Rao");
        ResultActions first = create("it-key", "idem-settle-1", json)
                .andExpect(status().isCreated())
                .andExpect(header().exists("Location"))
                .andExpect(jsonPath("$.corridor").value("INR-EUR"))
                .andExpect(jsonPath("$.amount").value(2500.0))
                .andExpect(jsonPath("$.amountCurrency").value("EUR"))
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
        // The demo key is in the README, so it must not work unless a deployment sets it.
        create("local-demo-key", "idem-nokey-01", json).andExpect(status().isUnauthorized());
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
    void theApplicationSignsInToThePolicyWhenAClientIsSet() {
        var registrations = context.getBeanProvider(
                org.springframework.security.oauth2.client.registration.ClientRegistrationRepository.class);
        var signedIn = new com.animesh.payments.config.CorridorProperties.Policy("http://127.0.0.1:1", null,
                "route-policy", 0, null);
        var settings = new com.animesh.payments.config.CorridorProperties(null, signedIn, null, null, null, null, null);
        RestClient client = org.springframework.test.util.ReflectionTestUtils.invokeMethod(
                new com.animesh.payments.config.HttpClientConfig(), "policyRestClient", RestClient.builder(), settings,
                registrations);
        org.assertj.core.api.Assertions.assertThatThrownBy(
                () -> client.get().uri("/v1/policy").retrieve().toBodilessEntity())
                .hasMessageContaining("Could not sign in"); // Keycloak is not running in this test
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
            assertThat(relay.relayDue(OutboxEvent.Channel.WEBHOOK)).isGreaterThanOrEqualTo(1);
            OutboxEvent first = webhookOf(id);
            assertThat(first.getStatus()).isEqualTo(OutboxEvent.Status.PENDING);
            assertThat(first.getAttempts()).isEqualTo(1);
            assertThat(first.getLastError()).isNotBlank();

            String id2 = id(create("it-key", "idem-webhook-2",
                    body("901", "DE89370400440532013000", "FAMILY", "Asha Rao")
                            .replace("}", ",\"callbackUrl\":\"" + url + "\"}")));
            relay.relayDue(OutboxEvent.Channel.WEBHOOK);
            OutboxEvent second = webhookOf(id2);
            assertThat(second.getStatus()).isEqualTo(OutboxEvent.Status.SENT);
            String[] last = received.get(received.size() - 1);
            String timestamp = last[0].substring(2, last[0].indexOf(','));
            assertThat(last[0]).endsWith("v1=" + WebhookService.sign("merchant-it-secret", Long.parseLong(timestamp),
                    last[1]));
            assertThat(last[1]).contains("\"status\"").contains(id2).doesNotContain("Asha");
            assertThat(last[1]).contains("\"amountCurrency\":\"EUR\"");

            create("it-key", "idem-webhook-3", body("5", "ACC1", "FAMILY", "Asha Rao")
                    .replace("}", ",\"callbackUrl\":\"ftp://example.com/x\"}"))
                    .andExpect(status().isBadRequest());
        } finally {
            merchant.stop(0);
        }
    }
}
