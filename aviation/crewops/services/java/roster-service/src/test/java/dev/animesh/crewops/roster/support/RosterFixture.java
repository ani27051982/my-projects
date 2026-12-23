// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.support;

import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;

import org.springframework.jdbc.core.simple.JdbcClient;

import dev.animesh.crewops.roster.service.RuleSetProvider;

/**
 * Flyway-independent test data: a small network and roster written with plain SQL.
 *
 * <pre>
 * 2026-03-01  P0  L0  JFK 17:00 -> ORD 22:30 local NY  (R2's late duty, release 23:00 + ...)
 * 2026-03-02  P1  L1  JFK 08:00 -> BOS 09:30, L2 BOS 10:30 -> JFK 12:00   held by C1
 * 2026-03-02  P2  L3  JFK 13:00 -> BOS 14:30, L4 BOS 15:30 -> JFK 17:00   held by C2
 * spare legs: L5 JFK 06:00 -> BOS 07:00 (early deadhead), L6 BOS 15:00 -> ORD 23:00 NY (long deadhead)
 * crews: C1, C2 line holders; R1 free reserve; R2 reserve released late on 03-01
 * </pre>
 */
public class RosterFixture {

    public static final long VERSION = 100;
    private static final ZoneId NY = ZoneId.of("America/New_York");

    private final JdbcClient jdbc;
    private final RuleSetProvider rules;

    public RosterFixture(JdbcClient jdbc, RuleSetProvider rules) {
        this.jdbc = jdbc;
        this.rules = rules;
    }

    public void reset() {
        jdbc.sql("""
                TRUNCATE roster.assignment, roster.pairing_leg, roster.pairing, roster.crew_member,
                         roster.applied_option, roster.outbox_event, roster.duty_rule_set,
                         network.flight_leg, network.airport CASCADE""").update();
        jdbc.sql("UPDATE roster.roster_state SET version = ? WHERE id = 1").param(VERSION).update();
        rules.evict();

        airport("JFK", "America/New_York");
        airport("BOS", "America/New_York");
        airport("ORD", "America/Chicago");

        leg("L0", "JFK", "ORD", "2026-03-01T17:00", "2026-03-01T22:30");
        leg("L1", "JFK", "BOS", "2026-03-02T08:00", "2026-03-02T09:30");
        leg("L2", "BOS", "JFK", "2026-03-02T10:30", "2026-03-02T12:00");
        leg("L3", "JFK", "BOS", "2026-03-02T13:00", "2026-03-02T14:30");
        leg("L4", "BOS", "JFK", "2026-03-02T15:30", "2026-03-02T17:00");
        leg("L5", "JFK", "BOS", "2026-03-02T06:00", "2026-03-02T07:00");
        leg("L6", "BOS", "ORD", "2026-03-02T15:00", "2026-03-02T23:00");

        crew("C1", false);
        crew("C2", false);
        crew("R1", true);
        crew("R2", true);

        pairing("P0", "2026-03-01", "L0");
        pairing("P1", "2026-03-02", "L1", "L2");
        pairing("P2", "2026-03-02", "L3", "L4");

        assign("C1", "P1");
        assign("C2", "P2");
        assign("R2", "P0");
    }

    public void airport(String iata, String tz) {
        jdbc.sql("INSERT INTO network.airport (iata, name, tz) VALUES (?, ?, ?)").params(iata, iata, tz).update();
    }

    /** Times are New York wall clock. */
    public void leg(String id, String origin, String dest, String dep, String arr) {
        var d = LocalDateTime.parse(dep).atZone(NY).toOffsetDateTime();
        var a = LocalDateTime.parse(arr).atZone(NY).toOffsetDateTime();
        jdbc.sql("""
                INSERT INTO network.flight_leg (leg_id, tail_no, flight_no, origin, dest, sched_dep, sched_arr, service_date)
                VALUES (?, 'N100', ?, ?, ?, ?, ?, ?)""")
                .params(id, "CO" + id, origin, dest, d, a, d.toLocalDate()).update();
    }

    public void crew(String id, boolean reserve) {
        jdbc.sql("INSERT INTO roster.crew_member (crew_id, base, rank, is_reserve) VALUES (?, 'JFK', 'CAPTAIN', ?)")
                .params(id, reserve).update();
    }

    public void pairing(String id, String date, String... legs) {
        jdbc.sql("INSERT INTO roster.pairing (pairing_id, service_date, base) VALUES (?, ?, 'JFK')")
                .params(id, LocalDate.parse(date)).update();
        for (int i = 0; i < legs.length; i++) {
            jdbc.sql("INSERT INTO roster.pairing_leg (pairing_id, seq, leg_id) VALUES (?, ?, ?)")
                    .params(id, i + 1, legs[i]).update();
        }
    }

    public void assign(String crew, String pairing) {
        jdbc.sql("INSERT INTO roster.assignment (crew_id, pairing_id, roster_version) VALUES (?, ?, 1)")
                .params(crew, pairing).update();
    }

    public void ruleSet(String json, boolean active) {
        jdbc.sql("""
                INSERT INTO roster.duty_rule_set (rule_set_id, version, body, active)
                VALUES (?::jsonb ->> 'rule_set_id', (?::jsonb ->> 'version')::int, ?::jsonb, ?)""")
                .params(json, json, json, active).update();
    }

    public long version() {
        return jdbc.sql("SELECT version FROM roster.roster_state WHERE id = 1").query(Long.class).single();
    }

    public long count(String sql, Object... params) {
        return jdbc.sql(sql).params(params).query(Long.class).single();
    }

    public JdbcClient jdbc() {
        return jdbc;
    }
}
