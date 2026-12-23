// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.util.List;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** ops.outbox_event: events waiting to be published, written in the business transaction. */
@Repository
public class OutboxRepository {

    public record OutboxRow(long id, String topic, String key, String payload) {
    }

    private final JdbcClient jdbc;

    public OutboxRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public void insert(String topic, String key, String payload) {
        jdbc.sql("INSERT INTO ops.outbox_event (topic, msg_key, payload) VALUES (?, ?, ?)")
                .params(topic, key, payload).update();
    }

    /** Oldest unsent rows, locked so that other replicas skip them. Call inside a transaction. */
    public List<OutboxRow> lockUnsent(int limit) {
        return jdbc.sql("""
                        SELECT id, topic, msg_key, payload FROM ops.outbox_event
                        WHERE sent_at IS NULL ORDER BY id LIMIT ? FOR UPDATE SKIP LOCKED""")
                .param(limit)
                .query((rs, n) -> new OutboxRow(rs.getLong(1), rs.getString(2), rs.getString(3), rs.getString(4)))
                .list();
    }

    public void markSent(long id) {
        jdbc.sql("UPDATE ops.outbox_event SET sent_at = now() WHERE id = ?").param(id).update();
    }

    public long unsent() {
        return jdbc.sql("SELECT count(*) FROM ops.outbox_event WHERE sent_at IS NULL").query(Long.class).single();
    }
}
