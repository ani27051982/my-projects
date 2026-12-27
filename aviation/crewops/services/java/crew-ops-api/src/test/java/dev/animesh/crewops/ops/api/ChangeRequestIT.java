// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.user;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.util.Set;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.MediaType;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;
import org.springframework.transaction.support.TransactionTemplate;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.ops.service.ChangeRequestService;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.TopicProbe;

class ChangeRequestIT extends IntegrationTestBase {

    @Autowired
    ChangeRequestService service;

    @Autowired
    TransactionTemplate tx;

    private static final JwtRequestPostProcessor RITA = user("rules-rita", "rules-owner");
    private static final JwtRequestPostProcessor RAJ = user("rules-raj", "rules-owner");
    private static final JwtRequestPostProcessor MIA = user("ml-mia", "ml-owner");
    private static final JwtRequestPostProcessor MAX = user("ml-max", "ml-owner");

    private String create(JwtRequestPostProcessor who, String kind, String subject) throws Exception {
        String body = mvc.perform(post("/api/v1/change-requests").with(who).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"kind\": \"%s\", \"subject\": \"%s\"}".formatted(kind, subject)))
                .andExpect(status().isCreated())
                .andExpect(jsonPath("$.status").value("PENDING"))
                .andReturn().getResponse().getContentAsString();
        return EventJson.mapper().readTree(body).get("request_id").asString();
    }

    private long audited(String action, String requestId) {
        return count("SELECT count(*) FROM ops.audit_event WHERE action = ? AND subject = ?", action, requestId);
    }

    @Test
    void aRuleSetThatIsNotStoredCannotBeRequestedOrApproved() throws Exception {
        mvc.perform(post("/api/v1/change-requests").with(RITA).contentType(MediaType.APPLICATION_JSON)
                        .content("{\"kind\": \"RULE_SET\", \"subject\": \"faa-part117-simplified:77\"}"))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.detail", containsString("faa-part117-simplified:77 is not stored")));

        String id = create(RITA, "RULE_SET", "faa-part117-simplified:2");
        jdbc.sql("DELETE FROM roster.duty_rule_set").update();
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(RAJ)).andExpect(status().isUnprocessableContent());
        assertThat(count("SELECT count(*) FROM ops.change_request WHERE status = 'PENDING'")).isOne();
        assertThat(audited("CHANGE_APPROVED", id)).isZero();
    }

    @Test
    void ruleSetApprovalNeedsASecondRulesOwnerAndPublishesRulesChanged() throws Exception {
        String id = create(RITA, "RULE_SET", "faa-part117-simplified:2");

        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(RITA))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.detail", containsString("four-eyes")));
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(MIA))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.detail", containsString("rules-owner")));

        try (TopicProbe probe = new TopicProbe(KAFKA.getBootstrapServers(), Topics.RULES_CHANGED)) {
            mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(RAJ))
                    .andExpect(status().isOk())
                    .andExpect(jsonPath("$.status").value("APPROVED"))
                    .andExpect(jsonPath("$.approved_by").value("rules-raj"));
            ConsumerRecord<String, String> record = probe.await(1, v -> v.contains("rules-raj")).getFirst();
            assertThat(record.key()).isEqualTo("faa-part117-simplified");
            assertThat(ContractFiles.validateEvent(Topics.RULES_CHANGED, record.value())).isEmpty();
            RulesChanged event = EventJson.read(record.value(), RulesChanged.class);
            assertThat(event.version()).isEqualTo(2);
            assertThat(event.ruleSetId()).isEqualTo("faa-part117-simplified");
        }
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(RAJ)).andExpect(status().isConflict());
        assertThat(count("SELECT count(*) FROM ops.audit_event WHERE action = 'CHANGE_APPROVED'")).isOne();
    }

    @Test
    void modelPromotionMovesTheChampionAliasInMlflow() throws Exception {
        String id = create(MIA, "MODEL_PROMOTION", "delay-forecaster:7");

        // The approval is recorded even while MLflow is away; the alias follows when it is back.
        mlflow.fail = true;
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(MAX)).andExpect(status().isOk());
        assertThat(count("SELECT count(*) FROM ops.change_request WHERE status = 'APPROVED'")).isOne();
        assertThat(mlflow.calls).isEmpty();

        mlflow.fail = false;
        await().atMost(Duration.ofSeconds(30)).until(() -> audited("MODEL_PROMOTED", id) == 1);
        assertThat(mlflow.calls).containsExactly("delay-forecaster@champion=7");
        mvc.perform(get("/api/v1/change-requests").with(viewer()))
                .andExpect(jsonPath("$[0].request_id").value(id))
                .andExpect(jsonPath("$[0].kind").value("MODEL_PROMOTION"));
    }

    /** The alias moves only after the commit: an approval that is rolled back leaves MLflow alone. */
    @Test
    void anApprovalThatIsNotRecordedMovesNoAlias() throws Exception {
        String rolledBack = create(MIA, "MODEL_PROMOTION", "delay-forecaster:8");
        tx.executeWithoutResult(status -> {
            service.approve(rolledBack, "ml-max", Set.of("ml-owner"));
            status.setRollbackOnly();
        });
        String recorded = create(MIA, "MODEL_PROMOTION", "delay-forecaster:9");
        mvc.perform(post("/api/v1/change-requests/{id}/approve", recorded).with(MAX)).andExpect(status().isOk());
        await().atMost(Duration.ofSeconds(30)).until(() -> audited("MODEL_PROMOTED", recorded) == 1);
        assertThat(mlflow.calls).containsExactly("delay-forecaster@champion=9");
    }

    @Test
    void aPromotionThatMlflowRefusesIsMarkedFailed() throws Exception {
        String id = create(MIA, "MODEL_PROMOTION", "delay-forecaster:404");
        mlflow.refuse = true;
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(MAX)).andExpect(status().isOk());
        await().atMost(Duration.ofSeconds(30)).until(() -> audited("MODEL_PROMOTION_FAILED", id) == 1);
        mvc.perform(get("/api/v1/change-requests").with(viewer())).andExpect(jsonPath("$[0].status").value("FAILED"));
        assertThat(count("SELECT count(*) FROM ops.outbox_event WHERE sent_at IS NULL")).isZero();
    }

    @Test
    void requestsAreValidatedAndRoleChecked() throws Exception {
        String bad = "{\"kind\": \"RULE_SET\", \"subject\": \"%s\"}";
        for (String subject : new String[]{"no-version", ":3", "rs:", "rs:two"}) {
            mvc.perform(post("/api/v1/change-requests").with(RITA).contentType(MediaType.APPLICATION_JSON)
                    .content(bad.formatted(subject))).andExpect(status().isBadRequest());
        }
        mvc.perform(post("/api/v1/change-requests").with(RITA).contentType(MediaType.APPLICATION_JSON)
                .content("{\"subject\": \"rs:1\"}")).andExpect(status().isBadRequest());
        mvc.perform(post("/api/v1/change-requests").with(viewer()).contentType(MediaType.APPLICATION_JSON)
                .content("{\"kind\": \"RULE_SET\", \"subject\": \"rs:1\"}")).andExpect(status().isForbidden());
        mvc.perform(post("/api/v1/change-requests/{id}/approve", "cr-none").with(RAJ)).andExpect(status().isNotFound());
        mvc.perform(post("/api/v1/change-requests/{id}/approve", "cr-none").with(user("ops-anna", "controller")))
                .andExpect(status().isForbidden());
    }
}
