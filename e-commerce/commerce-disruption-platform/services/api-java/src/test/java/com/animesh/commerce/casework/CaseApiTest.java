// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.animesh.commerce.PlatformTest;
import com.animesh.commerce.idempotency.IdempotencyStore;
import com.animesh.commerce.investigation.InvestigationRepository;
import com.animesh.commerce.outbox.OutboxRepository;
import com.animesh.commerce.policy.PolicyEngine;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.function.Executable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.test.web.servlet.request.MockMvcRequestBuilders;
import tools.jackson.databind.JsonNode;

/** Cases from opening to the recorded outcome, over HTTP. */
class CaseApiTest extends PlatformTest {
    private static final Map<String, Object> CASE = Map.of("disruptionType", "carrier_outage", "summary", "Hub 7 closed");
    private static final Map<String, Object> APPROVE = Map.of("decision", "APPROVED", "reason", "Within policy",
            "actionType", "split_shipment", "estimatedCost", 1200);
    @Autowired private OutboxRepository outbox;
    @Autowired private DisruptionCaseRepository cases;

    @Test
    void aCaseGoesFromOpenToDecidedToClosed() throws Exception {
        String id = newCase("t-life", "Hub 7 closed");
        String path = "/api/v1/cases/" + id;
        post(path + "/outcome", Map.of("delayHours", 5), analyst("t-life"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("CASE_STATUS_CONFLICT"));
        post(path + "/approvals", APPROVE, approver("t-life")).andExpect(status().isCreated())
                .andExpect(jsonPath("$.policyVersion").isNotEmpty()).andExpect(jsonPath("$.investigationId").isEmpty());
        get(path, analyst("t-life")).andExpect(jsonPath("$.status").value("DECIDED"))
                .andExpect(jsonPath("$.decision.checkerSubject").value("approver-1"))
                .andExpect(jsonPath("$.outcome").isEmpty());
        post(path + "/approvals", APPROVE, approver("t-life"))
                .andExpect(status().isConflict()).andExpect(jsonPath("$.code").value("DECISION_ALREADY_RECORDED"));
        post(path + "/outcome", Map.of("delayHours", 9000), analyst("t-life")).andExpect(status().isBadRequest());
        post(path + "/outcome", Map.of("stockoutHours", 30.5, "delayHours", 12, "notes", "As forecast"),
                analyst("t-life")).andExpect(status().isCreated());
        get(path, approver("t-life")).andExpect(jsonPath("$.status").value("CLOSED"))
                .andExpect(jsonPath("$.outcome.stockoutHours").value(30.5))
                .andExpect(jsonPath("$.outcome.delayHours").value(12.0))
                .andExpect(jsonPath("$.outcome.notes").value("As forecast"));
        List<String> told = outbox.findByAggregateIdOrderByCreatedAt(id).stream()
                .map(event -> JSON.readTree(event.getPayload()).get("status").asString()).toList();
        assertThat(told).containsExactly("OPEN", "DECIDED", "CLOSED");
        assertThat(outbox.findByAggregateIdOrderByCreatedAt(id).get(0).getPayload()).doesNotContain("Hub 7");
    }

    @Test
    void onlyASecondPersonWithinPolicyMayApprove() throws Exception {
        String id = newCase("t-policy", "Hub 8 closed");
        String path = "/api/v1/cases/" + id + "/approvals";
        post(path, APPROVE, analyst("t-policy")).andExpect(status().isForbidden());
        post(path, APPROVE, as("analyst-1", "t-policy", "APPROVER")).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MAKER_CHECKER_SEPARATION_REQUIRED"));
        post(path, Map.of("decision", "APPROVED", "reason", "x"), approver("t-policy"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("APPROVAL_DETAILS_REQUIRED"));
        post(path, Map.of("decision", "APPROVED", "reason", "x", "actionType", "split_shipment"), approver("t-policy"))
                .andExpect(status().isBadRequest()).andExpect(jsonPath("$.code").value("APPROVAL_DETAILS_REQUIRED"));
        post(path, Map.of("decision", "APPROVED", "reason", "x", "actionType", "split_shipment", "estimatedCost", 5001),
                approver("t-policy")).andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.violations[0]").value("Estimated cost 5001 is above the limit of 5000."));
        post(path, Map.of("decision", "MAYBE", "reason", "x"), approver("t-policy")).andExpect(status().isBadRequest());
        post("/api/v1/cases/" + id + "/approvals", APPROVE, approver("t-other")).andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("CASE_NOT_FOUND"));
        post(path, Map.of("decision", "REJECTED", "reason", "Not needed"), approver("t-policy"))
                .andExpect(status().isCreated()).andExpect(jsonPath("$.policyVersion").isEmpty());
    }

    @Test
    void aRepeatedRequestReturnsTheFirstCase() throws Exception {
        String[] key = {"Idempotency-Key", "idem-key-1"};
        JsonNode first = json(post("/api/v1/cases", CASE, analyst("t-idem"), key).andExpect(status().isCreated()));
        post("/api/v1/cases", CASE, analyst("t-idem"), key).andExpect(status().isOk())
                .andExpect(header().string("Idempotent-Replayed", "true"))
                .andExpect(jsonPath("$.id").value(first.get("id").asString()));
        post("/api/v1/cases", Map.of("disruptionType", "carrier_outage", "summary", "Other"), analyst("t-idem"), key)
                .andExpect(status().isUnprocessableContent()).andExpect(jsonPath("$.code").value("IDEMPOTENCY_KEY_REUSED"));
        post("/api/v1/cases", Map.of("disruptionType", "supplier_delay", "summary", "Hub 7 closed"), analyst("t-idem"), key)
                .andExpect(status().isUnprocessableContent());
        post("/api/v1/cases", CASE, analyst("t-idem-2"), key).andExpect(status().isCreated());
        post("/api/v1/cases", CASE, analyst("t-idem"), "Idempotency-Key", "short").andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_IDEMPOTENCY_KEY"));
    }

    @Test
    void theListIsPagedNewestFirstAndStaysInsideTheTenant() throws Exception {
        for (int i = 1; i <= 3; i++) newCase("t-list", "Case " + i);
        newCase("t-list-other", "Not visible");
        JsonNode first = json(get("/api/v1/cases?limit=2", analyst("t-list")).andExpect(status().isOk()));
        assertThat(first.size()).isEqualTo(2);
        assertThat(first.get(0).get("summary").asString()).isEqualTo("Case 3");
        JsonNode rest = json(get("/api/v1/cases?before=" + first.get(1).get("createdAt").asString(), analyst("t-list")));
        assertThat(rest.size()).isEqualTo(1);
        assertThat(rest.get(0).get("summary").asString()).isEqualTo("Case 1");
        get("/api/v1/cases?limit=201", analyst("t-list")).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
        get("/api/v1/cases/" + first.get(0).get("id").asString() + "/events", analyst("t-list"))
                .andExpect(status().isOk()).andExpect(jsonPath("$.length()").value(0));
    }

    @Test
    void callersNeedATokenATenantAndTheRightRole() throws Exception {
        mvc.perform(MockMvcRequestBuilders.get("/api/v1/cases")).andExpect(status().isUnauthorized());
        get("/api/v1/cases", as("u", null, "OPS_ANALYST")).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("TENANT_SCOPE_REQUIRED"));
        get("/api/v1/cases", as("u", " ", "OPS_ANALYST")).andExpect(status().isForbidden());
        get("/api/v1/cases", as("u", "t", "VISITOR")).andExpect(status().isForbidden());
        post("/api/v1/cases", CASE, approver("t")).andExpect(status().isForbidden());
        post("/api/v1/cases", Map.of("disruptionType", "meteor", "summary", "x"), analyst("t"))
                .andExpect(status().isBadRequest());
        mvc.perform(MockMvcRequestBuilders.get("/actuator/health/liveness")).andExpect(status().isOk());
        mvc.perform(MockMvcRequestBuilders.get("/actuator/metrics")).andExpect(status().isUnauthorized());
    }

    /** Two requests at the same moment: the database lets one in, and the loser gets a clear answer. */
    @Test
    void lostRacesAreAnsweredClearly() {
        Jwt jwt = Jwt.withTokenValue("t").header("alg", "none").subject("s").claim("tenant_id", "t").build();
        DisruptionCaseRepository store = mock(DisruptionCaseRepository.class);
        CaseService service = mock(CaseService.class);
        IdempotencyStore keys = mock(IdempotencyStore.class);
        when(service.open(any())).thenThrow(new DataIntegrityViolationException("unique"));
        DisruptionCase winner = new DisruptionCase("case-w", "t", "carrier_outage", "Hub", "x", "key-123456", null, Instant.now());
        when(keys.find("t", "key-123456")).thenReturn(Optional.of("case-foreign"));
        when(store.findById("case-foreign")).thenReturn(Optional.of(
                new DisruptionCase("case-foreign", "other", "carrier_outage", "Hub", "x", null, null, Instant.now())));
        when(store.findByTenantIdAndIdempotencyKey("t", "key-123456")).thenReturn(Optional.empty(), Optional.of(winner),
                Optional.empty(), Optional.empty());
        CaseController controller = new CaseController(store, new CaseAccess(store), service, keys, null, null, null, clock);
        var request = new CaseController.CreateCase("carrier_outage", "Hub");
        assertThat(controller.create(request, "key-123456", jwt).getBody().id()).isEqualTo("case-w");
        assertFails(DataIntegrityViolationException.class, () -> controller.create(request, "key-123456", jwt));

        InvestigationRepository none = mock(InvestigationRepository.class);
        ApprovalDecisionRepository decisions = mock(ApprovalDecisionRepository.class);
        when(store.findById("case-w")).thenReturn(Optional.of(winner));
        when(decisions.findByCaseIdAndTenantId(anyString(), anyString())).thenReturn(Optional.empty());
        when(service.decide(any(), any())).thenThrow(new DataIntegrityViolationException("unique"));
        ApprovalController approvals = new ApprovalController(new CaseAccess(store), service, decisions, none,
                context.getBean(PolicyEngine.class), clock);
        assertFails(ApprovalConflictException.class, () -> approvals.decide("case-w",
                new ApprovalController.DecisionRequest("REJECTED", "no", null, BigDecimal.ZERO, null), jwt));

        winner.decided();
        when(service.close(any(), any())).thenThrow(new DataIntegrityViolationException("unique"));
        assertFails(CaseStatusException.class, () -> approvals.close("case-w",
                new ApprovalController.OutcomeRequest(null, 5.0, null), jwt));
    }

    private static void assertFails(Class<? extends Throwable> type, Executable action) {
        org.junit.jupiter.api.Assertions.assertThrows(type, action);
    }
}
