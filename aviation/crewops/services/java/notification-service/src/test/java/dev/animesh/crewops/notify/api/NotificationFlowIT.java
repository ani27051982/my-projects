// Author: Animesh Kumar Dubey
package dev.animesh.crewops.notify.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;
import static org.springframework.security.test.web.servlet.request.SecurityMockMvcRequestPostProcessors.jwt;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.time.Instant;
import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.test.web.servlet.request.RequestPostProcessor;

import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.common.events.BriefingReady;
import dev.animesh.crewops.common.events.Change;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RosterChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.security.ServiceTokenFilter;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.notify.channel.SandboxChannel;
import dev.animesh.crewops.notify.domain.CrewMessage;
import dev.animesh.crewops.notify.domain.MessageStatus;
import dev.animesh.crewops.notify.service.AckTracker;
import dev.animesh.crewops.notify.service.OutboxRelay;
import dev.animesh.crewops.notify.support.IntegrationTestBase;

class NotificationFlowIT extends IntegrationTestBase {

    @Autowired
    OutboxRelay relay;

    @Autowired
    dev.animesh.crewops.notify.service.BriefingTracker briefings;

    @Autowired
    org.springframework.kafka.config.KafkaListenerEndpointRegistry listeners;

    @Autowired
    AckTracker acks;

    @Autowired
    SandboxChannel sandbox;

    @Autowired
    MeterRegistry meters;

    private List<CrewMessage> messages(String optionId) {
        return mongo.find(new Query(Criteria.where("option_id").is(optionId)), CrewMessage.class);
    }

    private void publishChange(String optionId, List<String> crews, Change... changes) throws Exception {
        String json = EventJson.write(new RosterChanged("ev-" + optionId, Instant.now(), optionId, "sc-1", 119, crews,
                List.of(changes), null, "ops-anna"));
        assertThat(ContractFiles.validateEvent(Topics.ROSTER_CHANGED, json)).isEmpty();
        kafka.send(Topics.ROSTER_CHANGED, crews.getFirst(), json).get();
    }

    private static org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder withToken(
            org.springframework.test.web.servlet.request.MockHttpServletRequestBuilder b) {
        return b.header(ServiceTokenFilter.HEADER, "test-token");
    }

    private static RequestPostProcessor crew(String crewId) {
        return jwt().jwt(j -> j.claim("crew_id", crewId)).authorities(new SimpleGrantedAuthority("ROLE_crew"));
    }

    private static RequestPostProcessor opsRole(String role) {
        return jwt().authorities(new SimpleGrantedAuthority("ROLE_" + role));
    }

    @Test
    void eachAffectedCrewGetsOneMessageThatCanBeAcknowledged() throws Exception {
        String briefing = EventJson.write(new BriefingReady("ev-b", Instant.now(), "brief-42", "shift-1", 1, true, false));
        assertThat(ContractFiles.validateEvent(Topics.BRIEFING_READY, briefing)).isEmpty();
        kafka.send(Topics.BRIEFING_READY, "brief-42", "not json").get();
        kafka.send(Topics.BRIEFING_READY, "brief-42", briefing).get();
        await().atMost(Duration.ofSeconds(30)).until(() -> briefings.latest().filter("brief-42"::equals).isPresent());

        publishChange("opt-1", List.of("C-041", "R-007"), Change.reserve("P-0412", "C-041", "R-007"));
        await().atMost(Duration.ofSeconds(30)).until(() -> messages("opt-1").size() == 2);
        publishChange("opt-1", List.of("C-041", "R-007"), Change.reserve("P-0412", "C-041", "R-007"));
        Thread.sleep(1000);
        assertThat(messages("opt-1")).hasSize(2).allMatch(m -> m.status() == MessageStatus.PENDING
                && m.channel().equals("sandbox") && m.rosterVersion() == 119);

        // Other tests in this context may leave messages of their own due, so count only this option's messages.
        assertThat(relay.relay()).isGreaterThanOrEqualTo(2);
        relay.relay();
        assertThat(messages("opt-1")).hasSize(2).allMatch(m -> m.status() == MessageStatus.SENT && m.attempts() == 1 && m.sentAt() != null);
        assertThat(sandbox.delivered()).extracting(CrewMessage::crewId).contains("C-041", "R-007");

        String body = mvc.perform(withToken(get("/messages").param("crewId", "R-007")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$[0].crew_id").value("R-007"))
                .andExpect(jsonPath("$[0].status").value("SENT"))
                .andExpect(jsonPath("$[0].id").doesNotExist())
                .andReturn().getResponse().getContentAsString();
        assertThat(body).contains("called from reserve to fly pairing P-0412").contains("brief-42");
        // Only the crew it is for, or an ops role, may read or acknowledge it.
        mvc.perform(get("/messages").param("crewId", "R-007").with(crew("C-041"))).andExpect(status().isForbidden());
        mvc.perform(get("/messages").param("crewId", "R-007").with(crew("R-007"))).andExpect(status().isOk());
        String messageId = EventJson.mapper().readTree(body).get(0).get("message_id").asString();

        for (var stranger : List.of(crew("C-041"), jwt(), opsRole("viewer"))) {
            mvc.perform(post("/acks/{id}", messageId).with(stranger)).andExpect(status().isForbidden());
        }
        mvc.perform(post("/acks/{id}", messageId).with(crew("R-007")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("ACKED"))
                .andExpect(jsonPath("$.acked_at").exists());
        mvc.perform(withToken(post("/acks/{id}", messageId))).andExpect(status().isOk())
                .andExpect(jsonPath("$.status").value("ACKED"));
        mvc.perform(withToken(post("/acks/{id}", "nope"))).andExpect(status().isNotFound());
    }

    @Test
    void everyReplicaReadsAllBriefings() {
        // In a group shared by two replicas, only one of them would hear of a briefing.
        assertThat(listeners.getListenerContainers())
                .filteredOn(c -> List.of(c.getContainerProperties().getTopics()).equals(List.of(Topics.BRIEFING_READY)))
                .singleElement().satisfies(c -> assertThat(c.getGroupId()).startsWith("notification-service-briefings-"));
    }

    @Test
    void anUnreachableCrewIsRetriedWithBackoffAndThenUndelivered() throws Exception {
        publishChange("opt-2", List.of("C-FAIL"), Change.cancel("L9", "P-1"));
        await().atMost(Duration.ofSeconds(30)).until(() -> messages("opt-2").size() == 1);
        String id = messages("opt-2").getFirst().messageId();

        mvc.perform(withToken(post("/acks/{id}", id))).andExpect(status().isConflict());

        Instant start = clock.instant();
        assertThat(relay.relay()).isOne();
        CrewMessage afterOne = messages("opt-2").getFirst();
        assertThat(afterOne.status()).isEqualTo(MessageStatus.PENDING);
        assertThat(afterOne.attempts()).isOne();
        assertThat(afterOne.nextAttemptAt()).isEqualTo(start.plusSeconds(5));
        assertThat(relay.relay()).as("not due yet").isZero();

        for (int attempt = 2; attempt <= 6; attempt++) {
            clock.advance(Duration.ofMinutes(10));
            assertThat(relay.relay()).isOne();
        }
        CrewMessage last = messages("opt-2").getFirst();
        assertThat(last.status()).isEqualTo(MessageStatus.UNDELIVERED);
        assertThat(last.attempts()).isEqualTo(6);
        assertThat(last.nextAttemptAt()).isNull();
        clock.advance(Duration.ofHours(1));
        assertThat(relay.relay()).isZero();
        assertThat(meters.counter("crewops.notify.delivery", "result", "undelivered").count()).isPositive();
    }

    @Test
    void unacknowledgedMessagesAreEscalatedAfterThirtyMinutes() throws Exception {
        publishChange("opt-3", List.of("C-1", "C-2"),
                Change.swap("C-1", "P-1", "C-2", "P-2"), Change.deadhead(null, "L5", "P-1"));
        await().atMost(Duration.ofSeconds(30)).until(() -> messages("opt-3").size() == 2);
        relay.relay();

        clock.advance(Duration.ofMinutes(29));
        assertThat(acks.check()).isZero();
        clock.advance(Duration.ofMinutes(2));
        assertThat(acks.check()).isEqualTo(2);
        assertThat(acks.check()).isZero();
        assertThat(acks.escalatedOpen()).isEqualTo(2);
        assertThat(meters.get("crewops.notify.escalated").gauge().value()).isEqualTo(2.0);
        assertThat(messages("opt-3")).allMatch(CrewMessage::escalated);

        acks.ack(messages("opt-3").getFirst().messageId());
        acks.check();
        assertThat(acks.escalatedOpen()).isOne();
    }

    @Test
    void anUnreadableEventGoesToTheDeadLetterTopic() throws Exception {
        kafka.send(Topics.ROSTER_CHANGED, "roster", "not json").get();
        await().atMost(Duration.ofSeconds(30)).untilAsserted(() -> assertThat(meters.find("crewops.events")
                .tags("topic", Topics.ROSTER_CHANGED, "outcome", "dlq").counter()).isNotNull());
    }

    @Test
    void aMessageWithoutAnAttemptTimeIsNotPickedUp() {
        mongo.insert(CrewMessage.pending("m-x", "C-9", "opt-x", 1, "t", clock.instant()));
        mongo.updateFirst(new Query(Criteria.where("message_id").is("m-x")), new Update().unset("next_attempt_at"),
                CrewMessage.class);
        assertThat(relay.relay()).isZero();
    }

    @Test
    void endpointsNeedAuthentication() throws Exception {
        mvc.perform(get("/messages").param("crewId", "C-1")).andExpect(status().isUnauthorized());
        mvc.perform(get("/messages").param("crewId", "C-1").header(ServiceTokenFilter.HEADER, "bad"))
                .andExpect(status().isUnauthorized());
        mvc.perform(get("/messages").param("crewId", "C-1").with(jwt())).andExpect(status().isForbidden());
        mvc.perform(get("/messages").param("crewId", "C-1").with(opsRole("viewer"))).andExpect(status().isOk())
                .andExpect(jsonPath("$.length()").value(0));
        mvc.perform(get("/actuator/health")).andExpect(status().isOk());
        mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk());
    }
}
