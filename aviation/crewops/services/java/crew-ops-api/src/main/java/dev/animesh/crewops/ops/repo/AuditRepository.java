// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.function.Consumer;
import java.util.stream.Stream;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

import tools.jackson.databind.JsonNode;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.ops.domain.AuditEntry;

/** ops.audit_event: insert and read only; there is no update or delete. */
@Repository
public class AuditRepository {

    private final JdbcClient jdbc;

    public AuditRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Transaction-scoped lock so appends are serialised and the chain never forks. */
    public void lockChain() {
        jdbc.sql("SELECT pg_advisory_xact_lock(hashtext('ops.audit_event'))").query((rs, n) -> 1).list();
    }

    public Optional<String> lastHash() {
        return jdbc.sql("SELECT hash FROM ops.audit_event ORDER BY id DESC LIMIT 1").query(String.class).optional();
    }

    public void insert(Instant at, String actor, String action, String subject, String detailJson, String prevHash,
                       String hash) {
        jdbc.sql("""
                        INSERT INTO ops.audit_event (at, actor, action, subject, detail, prev_hash, hash)
                        VALUES (?, ?, ?, ?, ?::jsonb, ?, ?)""")
                .params(Timestamp.from(at), actor, action, subject, detailJson, prevHash, hash)
                .update();
    }

    public List<AuditEntry> latest(int limit, String subject) {
        if (subject == null) {
            return jdbc.sql("SELECT *, detail::text AS detail_text FROM ops.audit_event ORDER BY id DESC LIMIT ?")
                    .param(limit).query(AuditRepository::row).list();
        }
        return jdbc.sql("""
                        SELECT *, detail::text AS detail_text FROM ops.audit_event WHERE subject = ?
                        ORDER BY id DESC LIMIT ?""")
                .params(subject, limit).query(AuditRepository::row).list();
    }

    /** Streams every row in id order. */
    public void forEach(Consumer<AuditEntry> consumer) {
        try (Stream<AuditEntry> rows = jdbc.sql("SELECT *, detail::text AS detail_text FROM ops.audit_event ORDER BY id")
                .query(AuditRepository::row).stream()) {
            rows.forEach(consumer);
        }
    }

    private static AuditEntry row(ResultSet rs, int n) throws SQLException {
        String detail = rs.getString("detail_text");
        JsonNode node = detail == null ? null : EventJson.mapper().readTree(detail);
        return new AuditEntry(rs.getLong("id"), rs.getTimestamp("at").toInstant(), rs.getString("actor"),
                rs.getString("action"), rs.getString("subject"), node, rs.getString("prev_hash"), rs.getString("hash"));
    }
}
