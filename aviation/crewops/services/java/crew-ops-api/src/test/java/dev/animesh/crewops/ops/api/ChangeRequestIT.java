// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.api;

import static dev.animesh.crewops.ops.support.Users.user;
import static dev.animesh.crewops.ops.support.Users.viewer;
import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.JwtRequestPostProcessor;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.TopicProbe;

class ChangeRequestIT extends IntegrationTestBase {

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

        mlflow.fail = true;
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(MAX)).andExpect(status().isBadGateway());
        assertThat(count("SELECT count(*) FROM ops.change_request WHERE status = 'PENDING'")).isOne();

        mlflow.fail = false;
        mvc.perform(post("/api/v1/change-requests/{id}/approve", id).with(MAX)).andExpect(status().isOk());
        assertThat(mlflow.calls).containsExactly("delay-forecaster@champion=7");
        mvc.perform(get("/api/v1/change-requests").with(viewer()))
                .andExpect(jsonPath("$[0].request_id").value(id))
                .andExpect(jsonPath("$[0].kind").value("MODEL_PROMOTION"));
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
