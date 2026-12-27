// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.api;

import static dev.animesh.crewops.roster.support.Requests.apply;
import static dev.animesh.crewops.roster.support.Requests.body;
import static dev.animesh.crewops.roster.support.Requests.reserve;
import static org.assertj.core.api.Assertions.assertThat;
import static org.hamcrest.Matchers.containsString;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Properties;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.redis.core.StringRedisTemplate;

import dev.animesh.crewops.common.events.ChangeType;
import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.common.events.RosterChanged;
import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.common.testing.ContractFiles;
import dev.animesh.crewops.roster.outbox.OutboxRelay;
import dev.animesh.crewops.roster.support.IntegrationTestBase;
import dev.animesh.crewops.roster.support.RosterFixture;

class RosterApplyIT extends IntegrationTestBase {

    @Autowired
    OutboxRelay relay;

    @Autowired
    StringRedisTemplate redis;

    private long current(String crew, String pairing) {
        return fixture.count("""
                SELECT count(*) FROM roster.assignment WHERE crew_id = ? AND pairing_id = ? AND valid_to IS NULL""",
                crew, pairing);
    }

    @Test
    void reserveTakesOverAPairingAndPublishesRosterChanged() throws Exception {
        mvc.perform(apply(body("opt-1", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.applied").value(true))
                .andExpect(jsonPath("$.roster_version").value(101));

        assertThat(fixture.version()).isEqualTo(101);
        assertThat(current("C1", "P1")).isZero();
        assertThat(current("R1", "P1")).isOne();
        assertThat(fixture.count("SELECT count(*) FROM roster.assignment WHERE crew_id = 'C1' AND valid_to IS NOT NULL"))
                .isOne();
        assertThat(fixture.count("SELECT roster_version FROM roster.assignment WHERE crew_id = 'R1'")).isEqualTo(101);
        assertThat(fixture.count("SELECT roster_version FROM roster.applied_option WHERE option_id = 'opt-1'"))
                .isEqualTo(101);
        assertThat(redis.opsForValue().get("crew:duty:R1")).contains("\"roster_version\":101");
        assertThat(redis.getExpire("crew:duty:R1")).isBetween(86_000L, 95_100L);

        String payload = fixture.jdbc().sql("SELECT payload::text FROM roster.outbox_event").query(String.class).single();
        assertThat(ContractFiles.validateEvent(Topics.ROSTER_CHANGED, payload)).isEmpty();

        try (KafkaConsumer<String, String> consumer = consumer()) {
            consumer.subscribe(List.of(Topics.ROSTER_CHANGED));
            consumer.poll(Duration.ofMillis(500));
            assertThat(relay.relay()).isEqualTo(1);
            assertThat(relay.relay()).isZero();
            ConsumerRecord<String, String> record = poll(consumer, "opt-1");
            assertThat(record.key()).as("one key, so one partition and one order").isEqualTo("roster");
            RosterChanged event = EventJson.read(record.value(), RosterChanged.class);
            assertThat(event.rosterVersion()).isEqualTo(101);
            assertThat(event.crewIds()).containsExactly("C1", "R1");
            assertThat(event.changes()).singleElement().extracting(c -> c.type()).isEqualTo(ChangeType.RESERVE);
            assertThat(event.approvedBy()).isEqualTo("ops-anna");
            assertThat(ContractFiles.validateEvent(Topics.ROSTER_CHANGED, record.value())).isEmpty();
        }
        assertThat(fixture.count("SELECT count(*) FROM roster.outbox_event WHERE sent_at IS NULL")).isZero();
    }

    @Test
    void repeatingAnOptionReturnsTheOriginalResult() throws Exception {
        mvc.perform(apply(body("opt-2", 100, reserve("P1", "C1", "R1")))).andExpect(status().isOk());
        mvc.perform(apply(body("opt-2", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.applied").value(true))
                .andExpect(jsonPath("$.roster_version").value(101));
        assertThat(fixture.version()).isEqualTo(101);
        assertThat(fixture.count("SELECT count(*) FROM roster.outbox_event")).isOne();
    }

    @Test
    void staleVersionIsAConflict() throws Exception {
        mvc.perform(apply(body("opt-3", 99, reserve("P1", "C1", "R1"))))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.applied").value(false))
                .andExpect(jsonPath("$.current_version").value(RosterFixture.VERSION));
        assertThat(current("C1", "P1")).isOne();
        assertThat(fixture.count("SELECT count(*) FROM roster.applied_option")).isZero();
    }

    @Test
    void guardRejectsAReserveWithoutEnoughRest() throws Exception {
        mvc.perform(apply(body("opt-4", 100, reserve("P1", "C1", "R2"))))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.applied").value(false))
                .andExpect(jsonPath("$.violations[0].crew_id").value("R2"))
                .andExpect(jsonPath("$.violations[0].code").value("MIN_REST"))
                .andExpect(jsonPath("$.violations[0].detail", containsString("pairing P1")));
        assertThat(fixture.version()).isEqualTo(100);
        assertThat(current("C1", "P1")).isOne();
        assertThat(fixture.count("SELECT count(*) FROM roster.outbox_event")).isZero();
    }

    @Test
    void guardRejectsACallOutThatPutsALaterDutyOverTheWeeklyLimit() throws Exception {
        // R1 flies 11.5 h of duty on each of 3 to 7 March: 57.5 h. P1 (5 h on 2 March) makes that 62.5 h on the 7th.
        for (int day = 3; day <= 7; day++) {
            String date = "2026-03-0" + day;
            fixture.leg("A" + day, "JFK", "BOS", date + "T08:00", date + "T12:00");
            fixture.leg("B" + day, "BOS", "JFK", date + "T14:30", date + "T18:30");
            fixture.pairing("H" + day, date, "A" + day, "B" + day);
            fixture.assign("R1", "H" + day);
        }

        mvc.perform(apply(body("opt-10", 100, reserve("P1", "C1", "R1"))))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.violations.length()").value(1))
                .andExpect(jsonPath("$.violations[0].crew_id").value("R1"))
                .andExpect(jsonPath("$.violations[0].code").value("FDP_168H"))
                .andExpect(jsonPath("$.violations[0].detail", containsString("pairing H7")));
        assertThat(fixture.version()).isEqualTo(100);
    }

    @Test
    void swapExchangesPairings() throws Exception {
        String changes = """
                [{"type": "SWAP", "crew_id": "C1", "pairing_id": "P1", "other_crew_id": "C2", "other_pairing_id": "P2"}]""";
        mvc.perform(apply(body("opt-5", 100, changes))).andExpect(status().isOk());
        assertThat(current("C1", "P2")).isOne();
        assertThat(current("C2", "P1")).isOne();
        assertThat(current("C1", "P1")).isZero();
    }

    @Test
    void deadheadIsAddedToThePairing() throws Exception {
        String changes = """
                [{"type": "DEADHEAD", "crew_id": "C1", "leg_id": "L5", "pairing_id": "P1"}]""";
        mvc.perform(apply(body("opt-6", 100, changes))).andExpect(status().isOk());
        assertThat(fixture.count("""
                SELECT count(*) FROM roster.pairing_leg WHERE pairing_id = 'P1' AND leg_id = 'L5' AND deadhead AND seq = 3"""))
                .isOne();
    }

    @Test
    void aLongDeadheadBreaksTheFdpLimit() throws Exception {
        String changes = """
                [{"type": "DEADHEAD", "leg_id": "L6", "pairing_id": "P1"}]""";
        mvc.perform(apply(body("opt-7", 100, changes)))
                .andExpect(status().isUnprocessableContent())
                .andExpect(jsonPath("$.violations[0].crew_id").value("C1"))
                .andExpect(jsonPath("$.violations[0].code").value("FDP_MAX"));
    }

    @Test
    void cancelRemovesALegFromThePairing() throws Exception {
        String changes = """
                [{"type": "CANCEL", "leg_id": "L2", "pairing_id": "P1"}]""";
        mvc.perform(apply(body("opt-8", 100, changes))).andExpect(status().isOk());
        assertThat(fixture.count("SELECT count(*) FROM roster.pairing_leg WHERE leg_id = 'L2' AND cancelled")).isOne();
        String payload = fixture.jdbc().sql("SELECT payload::text FROM roster.outbox_event").query(String.class).single();
        assertThat(EventJson.read(payload, RosterChanged.class).crewIds()).containsExactly("C1");
        assertThat(EventJson.read(payload, RosterChanged.class).pairingCrews()).isEqualTo(Map.of("P1", List.of("C1")));
        assertThat(ContractFiles.validateEvent(Topics.ROSTER_CHANGED, payload)).isEmpty();
        String key = fixture.jdbc().sql("SELECT msg_key FROM roster.outbox_event").query(String.class).single();
        assertThat(key).isEqualTo("roster");
    }

    @Test
    void cancellingALegOfAnUnheldPairingHasTheSameKey() throws Exception {
        fixture.pairing("P9", "2026-03-02", "L5");
        mvc.perform(apply(body("opt-9", 100, """
                [{"type": "CANCEL", "leg_id": "L5", "pairing_id": "P9"}]"""))).andExpect(status().isOk());
        String key = fixture.jdbc().sql("SELECT msg_key FROM roster.outbox_event").query(String.class).single();
        assertThat(key).isEqualTo("roster");
    }

    @Test
    void invalidChangesAreBadRequests() throws Exception {
        Map<String, String> cases = Map.of(
                "does not hold", reserve("P2", "C1", "R1"),
                "unknown crew", reserve("P1", "C1", "NOPE"),
                "already holds", reserve("P0", "R2", "R2"),
                "two different crews", """
                        [{"type": "SWAP", "crew_id": "C1", "pairing_id": "P1", "other_crew_id": "C1", "other_pairing_id": "P1"}]""",
                "unknown pairing", """
                        [{"type": "DEADHEAD", "leg_id": "L5", "pairing_id": "PX"}]""",
                "unknown leg", """
                        [{"type": "DEADHEAD", "leg_id": "LX", "pairing_id": "P1"}]""",
                "C2 does not hold", """
                        [{"type": "DEADHEAD", "crew_id": "C2", "leg_id": "L5", "pairing_id": "P1"}]""",
                "not a live leg", """
                        [{"type": "CANCEL", "leg_id": "L3", "pairing_id": "P1"}]""",
                "required", """
                        [{"type": "RESERVE", "pairing_id": "P1"}]""");
        for (var c : cases.entrySet()) {
            mvc.perform(apply(body("bad", 100, c.getValue())))
                    .andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.detail", containsString(c.getKey())));
        }
        mvc.perform(apply(body("bad", 100, "[]"))).andExpect(status().isBadRequest());
        mvc.perform(apply("{\"option_id\": \"x\", \"changes\": [{\"type\": \"CANCEL\"}]}")).andExpect(status().isBadRequest());
        assertThat(fixture.version()).isEqualTo(100);
    }

    private static KafkaConsumer<String, String> consumer() {
        Properties p = new Properties();
        p.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, KAFKA.getBootstrapServers());
        p.put(ConsumerConfig.GROUP_ID_CONFIG, "test-" + System.nanoTime());
        p.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        p.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        p.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        return new KafkaConsumer<>(p);
    }

    private static ConsumerRecord<String, String> poll(KafkaConsumer<String, String> consumer, String optionId) {
        long deadline = System.currentTimeMillis() + 20_000;
        while (System.currentTimeMillis() < deadline) {
            for (ConsumerRecord<String, String> r : consumer.poll(Duration.ofMillis(500))) {
                if (r.value().contains("\"" + optionId + "\"")) {
                    return r;
                }
            }
        }
        throw new AssertionError("no roster.changed.v1 record for " + optionId);
    }
}
