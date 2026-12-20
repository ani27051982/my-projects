// Author: Animesh Kumar Dubey
package com.animesh.commerce;

import static org.hamcrest.Matchers.hasSize;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.security.test.web.servlet.setup.SecurityMockMvcConfigurers.springSecurity;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.options;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.io.IOException;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.MediaType;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.request.RequestPostProcessor;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;

/**
 * Starts the whole application against a real PostgreSQL, so Flyway migrations, JPA mappings,
 * the RestClient wiring, security and CORS are all checked together.
 */
@SpringBootTest(properties = {"AGENT_SERVICE_TOKEN=", "management.health.redis.enabled=false",
        "REDIS_URL=redis://127.0.0.1:1/0", "spring.data.redis.timeout=200ms"})
class ApplicationIntegrationTest {
    private static final EmbeddedPostgres POSTGRES = start();

    @Autowired
    private WebApplicationContext context;
    private MockMvc mvc;

    private static EmbeddedPostgres start() {
        try {
            return EmbeddedPostgres.start();
        } catch (IOException error) {
            throw new IllegalStateException("Embedded PostgreSQL did not start", error);
        }
    }

    @DynamicPropertySource
    static void database(DynamicPropertyRegistry registry) {
        registry.add("spring.datasource.url", () -> POSTGRES.getJdbcUrl("postgres", "postgres"));
        registry.add("spring.datasource.username", () -> "postgres");
        registry.add("spring.datasource.password", () -> "postgres");
    }

    @AfterAll
    static void stop() throws IOException {
        POSTGRES.close();
    }

    @BeforeEach
    void setUp() {
        mvc = MockMvcBuilders.webAppContextSetup(context).apply(springSecurity()).build();
    }

    @Test
    void caseAndApprovalFlowRunsAgainstMigratedSchema() throws Exception {
        String body = mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-it", "OPS_ANALYST"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"disruptionType\":\"carrier_outage\",\"summary\":\"Hub closed\"}"))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("OPEN"))
                .andReturn().getResponse().getContentAsString();
        String caseId = body.replaceAll(".*\"id\":\"([^\"]+)\".*", "$1");

        mvc.perform(get("/api/v1/cases").with(user("maker", "tenant-it", "OPS_ANALYST")))
                .andExpect(status().isOk()).andExpect(jsonPath("$", hasSize(1)));
        mvc.perform(get("/api/v1/cases/" + caseId).with(user("other", "tenant-other", "OPS_ANALYST")))
                .andExpect(status().isNotFound());

        String approval = "{\"decision\":\"APPROVED\",\"reason\":\"Policy checked\","
                + "\"actionType\":\"reroute_inventory\",\"estimatedCost\":1200.50}";
        mvc.perform(post("/api/v1/cases/" + caseId + "/approvals").with(user("checker", "tenant-it", "APPROVER"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(approval.replace("1200.50", "9000")))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.code").value("POLICY_CHECK_FAILED"))
                .andExpect(jsonPath("$.violations[0]").value("Estimated cost 9000 is above the limit of 5000."));
        mvc.perform(post("/api/v1/cases/" + caseId + "/approvals").with(user("maker", "tenant-it", "APPROVER"))
                        .contentType(MediaType.APPLICATION_JSON).content(approval))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MAKER_CHECKER_SEPARATION_REQUIRED"));
        mvc.perform(post("/api/v1/cases/" + caseId + "/approvals").with(user("checker", "tenant-it", "APPROVER"))
                        .contentType(MediaType.APPLICATION_JSON).content(approval))
                .andExpect(status().isCreated()).andExpect(jsonPath("$.decision").value("APPROVED"))
                .andExpect(jsonPath("$.policyVersion").value("2026-12-20"))
                .andExpect(jsonPath("$.estimatedCost").value(1200.5));
        mvc.perform(post("/api/v1/cases/" + caseId + "/approvals").with(user("checker2", "tenant-it", "APPROVER"))
                        .contentType(MediaType.APPLICATION_JSON).content(approval))
                .andExpect(status().isConflict());
    }

    @Test
    void idempotencyKeyReturnsTheSameCaseEvenWithoutRedis() throws Exception {
        String body = "{\"disruptionType\":\"warehouse_backlog\",\"summary\":\"Backlog at DC-2\"}";
        String first = mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-idem", "OPS_ANALYST"))
                        .header("Idempotency-Key", "form-key-0001").contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isCreated()).andReturn().getResponse().getContentAsString();
        String caseId = first.replaceAll(".*\"id\":\"([^\"]+)\".*", "$1");
        mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-idem", "OPS_ANALYST"))
                        .header("Idempotency-Key", "form-key-0001").contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isOk())
                .andExpect(header().string("Idempotent-Replayed", "true"))
                .andExpect(jsonPath("$.id").value(caseId));
        mvc.perform(get("/api/v1/cases").with(user("maker", "tenant-idem", "OPS_ANALYST")))
                .andExpect(jsonPath("$", hasSize(1)));
        mvc.perform(get("/api/v1/cases/" + caseId + "/events").with(user("maker", "tenant-idem", "APPROVER")))
                .andExpect(status().isOk()).andExpect(jsonPath("$", hasSize(0)));
        mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-idem", "OPS_ANALYST"))
                        .header("Idempotency-Key", "bad key").contentType(MediaType.APPLICATION_JSON).content(body))
                .andExpect(status().isBadRequest());
    }

    @Test
    void knowledgeUploadNeedsAnEditorRoleAndAWorkingAgentService() throws Exception {
        String doc = "{\"sourceId\":\"refund-v1\",\"title\":\"Refunds\",\"category\":\"refund_policy\","
                + "\"text\":\"Refunds within 30 days.\"}";
        mvc.perform(post("/api/v1/knowledge/documents").with(user("a", "tenant-k", "OPS_ANALYST"))
                        .contentType(MediaType.APPLICATION_JSON).content(doc))
                .andExpect(status().isForbidden());
        mvc.perform(post("/api/v1/knowledge/documents").with(user("e", "tenant-k", "KNOWLEDGE_EDITOR"))
                        .contentType(MediaType.APPLICATION_JSON).content(doc))
                .andExpect(status().isServiceUnavailable());
        mvc.perform(get("/api/v1/knowledge/documents").with(user("a", "tenant-k", "OPS_ANALYST")))
                .andExpect(status().isOk()).andExpect(jsonPath("$", hasSize(0)));
    }

    @Test
    void investigationReportsUnavailableAgentAsRetryable() throws Exception {
        String body = mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-inv", "OPS_ANALYST"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"disruptionType\":\"supplier_delay\",\"summary\":\"Late\"}"))
                .andReturn().getResponse().getContentAsString();
        String caseId = body.replaceAll(".*\"id\":\"([^\"]+)\".*", "$1");
        String input = "{\"affectedSkus\":[\"sku-1\"],\"region\":\"west\",\"signals\":[{\"source\":\"supplier\","
                + "\"entity_id\":\"s-1\",\"description\":\"late\",\"observed_at\":\"2026-12-20T05:00:00Z\"}]}";
        mvc.perform(post("/api/v1/cases/" + caseId + "/investigations").with(user("maker", "tenant-inv", "OPS_ANALYST"))
                        .contentType(MediaType.APPLICATION_JSON).content(input))
                .andExpect(status().isServiceUnavailable())
                .andExpect(jsonPath("$.retryable").value(true));
    }

    @Test
    void securityRulesApply() throws Exception {
        mvc.perform(get("/api/v1/cases")).andExpect(status().isUnauthorized());
        mvc.perform(get("/api/v1/cases").with(user("u", "tenant-it", "UNKNOWN_ROLE")))
                .andExpect(status().isForbidden());
        mvc.perform(get("/api/v1/cases").with(jwt().authorities(new SimpleGrantedAuthority("ROLE_OPS_ANALYST"))))
                .andExpect(status().isForbidden()).andExpect(jsonPath("$.code").value("TENANT_SCOPE_REQUIRED"));
        mvc.perform(post("/api/v1/cases").with(user("maker", "tenant-it", "OPS_ANALYST"))
                        .contentType(MediaType.APPLICATION_JSON).content("{\"disruptionType\":\"bad\",\"summary\":\"\"}"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        mvc.perform(get("/actuator/health/liveness")).andExpect(status().isOk());
    }

    @Test
    void corsAllowsOnlyTheConsoleOrigin() throws Exception {
        mvc.perform(options("/api/v1/cases").header("Origin", "http://localhost:3000")
                        .header("Access-Control-Request-Method", "GET")
                        .header("Access-Control-Request-Headers", "Authorization"))
                .andExpect(status().isOk())
                .andExpect(header().string("Access-Control-Allow-Origin", "http://localhost:3000"));
        mvc.perform(options("/api/v1/cases").header("Origin", "http://evil.example")
                        .header("Access-Control-Request-Method", "GET"))
                .andExpect(status().isForbidden());
    }

    private static RequestPostProcessor user(String subject, String tenant, String role) {
        return jwt().jwt(token -> token.subject(subject).claim("tenant_id", tenant))
                .authorities(new SimpleGrantedAuthority("ROLE_" + role));
    }
}
