// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.repo;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/**
 * SQL for the roster schema. Reads network.flight_leg and network.airport (owned by Python).
 */
@Repository
public class RosterRepository {

    /** A leg with its scheduled times converted to the departure airport's time zone. */
    public record LegRow(String legId, OffsetDateTime dep, OffsetDateTime arr) {
    }

    /** A pairing_leg row joined to its flight_leg times. */
    public record PairingLegRow(String pairingId, int seq, String legId, boolean deadhead, boolean cancelled,
                                OffsetDateTime dep, OffsetDateTime arr) {
    }

    /** One stored version of a rule set. */
    public record RuleSetKey(String ruleSetId, int version) {
    }

    public record OutboxRow(long id, String topic, String key, String payload) {
    }

    private final JdbcClient jdbc;

    public RosterRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    // --- version ---------------------------------------------------------------------------

    public long lockVersion() {
        return jdbc.sql("SELECT version FROM roster.roster_state WHERE id = 1 FOR UPDATE").query(Long.class).single();
    }

    public long currentVersion() {
        return jdbc.sql("SELECT version FROM roster.roster_state WHERE id = 1").query(Long.class).single();
    }

    public void setVersion(long version) {
        jdbc.sql("UPDATE roster.roster_state SET version = ? WHERE id = 1").param(version).update();
    }

    public Optional<Long> appliedVersion(String optionId) {
        return jdbc.sql("SELECT roster_version FROM roster.applied_option WHERE option_id = ?")
                .param(optionId).query(Long.class).optional();
    }

    public void insertAppliedOption(String optionId, long version) {
        jdbc.sql("INSERT INTO roster.applied_option (option_id, roster_version) VALUES (?, ?)")
                .params(optionId, version).update();
    }

    // --- crews and assignments -------------------------------------------------------------

    public boolean crewExists(String crewId) {
        return jdbc.sql("SELECT count(*) FROM roster.crew_member WHERE crew_id = ?").param(crewId)
                .query(Long.class).single() > 0;
    }

    public boolean pairingExists(String pairingId) {
        return jdbc.sql("SELECT count(*) FROM roster.pairing WHERE pairing_id = ?").param(pairingId)
                .query(Long.class).single() > 0;
    }

    /** Current pairings (valid_to IS NULL) of each crew; crews without any map to an empty set. */
    public Map<String, Set<String>> currentPairings(Collection<String> crewIds) {
        Map<String, Set<String>> out = new HashMap<>();
        crewIds.forEach(c -> out.put(c, new HashSet<>()));
        if (crewIds.isEmpty()) {
            return out;
        }
        jdbc.sql("SELECT crew_id, pairing_id FROM roster.assignment WHERE valid_to IS NULL AND crew_id IN (:crews)")
                .param("crews", crewIds)
                .query((rs, n) -> Map.entry(rs.getString(1), rs.getString(2)))
                .list()
                .forEach(e -> out.get(e.getKey()).add(e.getValue()));
        return out;
    }

    public List<String> crewsOnPairing(String pairingId) {
        return jdbc.sql("""
                        SELECT crew_id FROM roster.assignment WHERE pairing_id = ? AND valid_to IS NULL ORDER BY crew_id""")
                .param(pairingId).query(String.class).list();
    }

    public Map<String, LocalDate> serviceDates(Collection<String> pairingIds) {
        Map<String, LocalDate> out = new HashMap<>();
        if (pairingIds.isEmpty()) {
            return out;
        }
        jdbc.sql("SELECT pairing_id, service_date FROM roster.pairing WHERE pairing_id IN (:ids)")
                .param("ids", pairingIds)
                .query((rs, n) -> Map.entry(rs.getString(1), rs.getObject(2, LocalDate.class)))
                .list()
                .forEach(e -> out.put(e.getKey(), e.getValue()));
        return out;
    }

    public void closeAssignment(String crewId, String pairingId) {
        jdbc.sql("""
                        UPDATE roster.assignment SET valid_to = now()
                        WHERE crew_id = ? AND pairing_id = ? AND valid_to IS NULL""")
                .params(crewId, pairingId).update();
    }

    public void insertAssignment(String crewId, String pairingId, long version) {
        jdbc.sql("INSERT INTO roster.assignment (crew_id, pairing_id, roster_version) VALUES (?, ?, ?)")
                .params(crewId, pairingId, version).update();
    }

    // --- legs ------------------------------------------------------------------------------

    public List<PairingLegRow> pairingLegs(Collection<String> pairingIds) {
        if (pairingIds.isEmpty()) {
            return List.of();
        }
        return jdbc.sql("""
                        SELECT pl.pairing_id, pl.seq, pl.leg_id, pl.deadhead, pl.cancelled,
                               fl.sched_dep, fl.sched_arr, a.tz
                        FROM roster.pairing_leg pl
                        JOIN network.flight_leg fl ON fl.leg_id = pl.leg_id
                        JOIN network.airport a ON a.iata = fl.origin
                        WHERE pl.pairing_id IN (:ids)
                        ORDER BY pl.pairing_id, pl.seq""")
                .param("ids", pairingIds)
                .query((rs, n) -> {
                    ZoneId tz = ZoneId.of(rs.getString("tz"));
                    return new PairingLegRow(rs.getString("pairing_id"), rs.getInt("seq"), rs.getString("leg_id"),
                            rs.getBoolean("deadhead"), rs.getBoolean("cancelled"),
                            local(rs.getObject("sched_dep", OffsetDateTime.class), tz),
                            local(rs.getObject("sched_arr", OffsetDateTime.class), tz));
                })
                .list();
    }

    public Optional<LegRow> leg(String legId) {
        return jdbc.sql("""
                        SELECT fl.leg_id, fl.sched_dep, fl.sched_arr, a.tz
                        FROM network.flight_leg fl JOIN network.airport a ON a.iata = fl.origin
                        WHERE fl.leg_id = ?""")
                .param(legId)
                .query((rs, n) -> {
                    ZoneId tz = ZoneId.of(rs.getString("tz"));
                    return new LegRow(rs.getString("leg_id"), local(rs.getObject("sched_dep", OffsetDateTime.class), tz),
                            local(rs.getObject("sched_arr", OffsetDateTime.class), tz));
                })
                .optional();
    }

    public void addPairingLeg(String pairingId, String legId, boolean deadhead) {
        jdbc.sql("""
                        INSERT INTO roster.pairing_leg (pairing_id, seq, leg_id, deadhead)
                        SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ? FROM roster.pairing_leg WHERE pairing_id = ?""")
                .params(pairingId, legId, deadhead, pairingId).update();
    }

    public int cancelPairingLeg(String pairingId, String legId) {
        return jdbc.sql("""
                        UPDATE roster.pairing_leg SET cancelled = TRUE
                        WHERE pairing_id = ? AND leg_id = ? AND NOT cancelled""")
                .params(pairingId, legId).update();
    }

    private static OffsetDateTime local(OffsetDateTime instant, ZoneId tz) {
        return instant.atZoneSameInstant(tz).toOffsetDateTime();
    }

    // --- rule sets -------------------------------------------------------------------------

    public Optional<RuleSetKey> activeRuleSet() {
        return jdbc.sql("""
                        SELECT rule_set_id, version FROM roster.duty_rule_set WHERE active
                        ORDER BY version DESC LIMIT 1""")
                .query((rs, n) -> new RuleSetKey(rs.getString(1), rs.getInt(2))).optional();
    }

    public String ruleSetBody(RuleSetKey key) {
        return jdbc.sql("SELECT body::text FROM roster.duty_rule_set WHERE rule_set_id = ? AND version = ?")
                .params(key.ruleSetId(), key.version()).query(String.class).single();
    }

    /** Makes the given version the only active one; false when that version is not stored. */
    public boolean activateRuleSet(String ruleSetId, int version) {
        long exists = jdbc.sql("SELECT count(*) FROM roster.duty_rule_set WHERE rule_set_id = ? AND version = ?")
                .params(ruleSetId, version).query(Long.class).single();
        if (exists == 0) {
            return false;
        }
        jdbc.sql("UPDATE roster.duty_rule_set SET active = (rule_set_id = ? AND version = ?)")
                .params(ruleSetId, version).update();
        return true;
    }

    // --- outbox ----------------------------------------------------------------------------

    public void insertOutbox(String topic, String key, String payload) {
        jdbc.sql("INSERT INTO roster.outbox_event (topic, msg_key, payload) VALUES (?, ?, ?::jsonb)")
                .params(topic, key, payload).update();
    }

    /** One relay at a time, until the transaction ends; false while another replica is sending. */
    public boolean lockRelay() {
        return jdbc.sql("SELECT pg_try_advisory_xact_lock(hashtext('roster.outbox_event'))")
                .query(Boolean.class).single();
    }

    public List<OutboxRow> unsent(int limit) {
        return jdbc.sql("""
                        SELECT id, topic, msg_key, payload::text FROM roster.outbox_event
                        WHERE sent_at IS NULL ORDER BY id LIMIT ?""")
                .param(limit)
                .query((rs, n) -> new OutboxRow(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)))
                .list();
    }

    public void markSent(long id) {
        jdbc.sql("UPDATE roster.outbox_event SET sent_at = now() WHERE id = ?").param(id).update();
    }
}
