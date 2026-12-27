// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.service;

import static dev.animesh.crewops.roster.support.Requests.body;
import static dev.animesh.crewops.roster.support.Requests.check;
import static dev.animesh.crewops.roster.support.Requests.reserve;
import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.kafka.core.KafkaTemplate;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RulesChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.support.IntegrationTestBase;

class RulesChangedIT extends IntegrationTestBase {

    @Autowired
    RuleSetProvider rules;

    @Autowired
    RosterRepository repo;

    @Autowired
    KafkaTemplate<String, String> kafka;

    private static String ruleSet(int version, int minRestHours) {
        return ContractFiles.read(ContractFiles.rulesFile())
                .replace("\"version\": 1", "\"version\": " + version)
                .replace("\"hours\": 10\n", "\"hours\": " + minRestHours + "\n");
    }

    @Test
    void usesTheBundledRulesWhenNoneIsActive() {
        assertThat(rules.guard().rules().key()).isEqualTo("faa-part117-simplified:1");
    }

    @Test
    void rulesChangedActivatesTheStoredVersion() throws Exception {
        fixture.ruleSet(ruleSet(1, 10), true);
        fixture.ruleSet(ruleSet(2, 20), false);
        assertThat(rules.guard().rules().version()).isEqualTo(1);

        String event = EventJson.write(new RulesChanged("e-1", Instant.now(), "faa-part117-simplified", 2, "rules-rita"));
        assertThat(ContractFiles.validateEvent(Topics.RULES_CHANGED, event)).isEmpty();
        kafka.send(Topics.RULES_CHANGED, "faa-part117-simplified", event).get();

        await().atMost(Duration.ofSeconds(30)).untilAsserted(() ->
                assertThat(rules.guard().rules().version()).isEqualTo(2));
        assertThat(fixture.count("SELECT version FROM roster.duty_rule_set WHERE active")).isEqualTo(2);

        // R2 was released at 23:00 on 03-01; P2 reports 12:00 on 03-02 = 13 h: legal at 10 h, not at 20 h.
        mvc.perform(check(body("r-1", 100, reserve("P2", "C2", "R2"))))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.violations[0].code").value("MIN_REST"));
    }

    /** Two pods share one database, but only one of them gets the event. */
    @Test
    void everyReplicaFollowsTheActiveVersion() {
        fixture.ruleSet(ruleSet(1, 10), true);
        fixture.ruleSet(ruleSet(2, 20), false);
        RuleSetProvider otherPod = new RuleSetProvider(repo);
        assertThat(otherPod.guard().rules().version()).isEqualTo(1);

        rules.activate("faa-part117-simplified", 2);

        assertThat(rules.guard().rules().version()).isEqualTo(2);
        assertThat(otherPod.guard().rules().version()).isEqualTo(2);
        assertThat(otherPod.guard()).as("compiled once per version").isSameAs(otherPod.guard());
    }

    @Test
    void anUnreadableEventGoesToTheDeadLetterTopicWithItsError() throws Exception {
        try (KafkaConsumer<String, String> consumer = new KafkaConsumer<>(Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers(),
                ConsumerConfig.GROUP_ID_CONFIG, "test-dlq", ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest"),
                new StringDeserializer(), new StringDeserializer())) {
            consumer.subscribe(List.of(Topics.RULES_CHANGED + ".dlq"));
            kafka.send(Topics.RULES_CHANGED, "faa-part117-simplified", "not json").get();

            List<String> dead = new ArrayList<>();
            await().atMost(Duration.ofSeconds(30)).untilAsserted(() -> {
                consumer.poll(Duration.ofMillis(200)).forEach(r -> dead.add(r.value()));
                assertThat(dead).hasSize(1);
            });
            var letter = EventJson.mapper().readTree(dead.getFirst());
            assertThat(letter.get("topic").asString()).isEqualTo(Topics.RULES_CHANGED);
            assertThat(letter.get("value").asString()).isEqualTo("not json");
            assertThat(letter.get("error").asString()).contains("not");
        }
    }

    @Test
    void anUnknownVersionKeepsTheCurrentRules() {
        assertThat(rules.activate("faa-part117-simplified", 77)).isFalse();
        assertThat(rules.guard().rules().version()).isEqualTo(1);
    }
}
