// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.util.List;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** ops.outbox_event: events and model promotions waiting to be sent, written in the business transaction. */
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

    /** Rows of this topic are not Kafka events: an approved model version that MLflow's champion alias has to follow. */
    public static final String CHAMPION = "mlflow.champion";

    /** One relay of a kind at a time, until the transaction ends; false while another replica is sending. */
    public boolean lockRelay(String kind) {
        return jdbc.sql("SELECT pg_try_advisory_xact_lock(hashtext(?))").param("ops.outbox_event:" + kind)
                .query(Boolean.class).single();
    }

    /** The oldest events for Kafka that are not sent yet. */
    public List<OutboxRow> unsentEvents(int limit) {
        return unsent("topic <> ?", limit);
    }

    /** The oldest approved model promotions that MLflow does not know yet. */
    public List<OutboxRow> unsentPromotions(int limit) {
        return unsent("topic = ?", limit);
    }

    private List<OutboxRow> unsent(String kind, int limit) {
        return jdbc.sql("SELECT id, topic, msg_key, payload FROM ops.outbox_event WHERE sent_at IS NULL AND "
                        + kind + " ORDER BY id LIMIT ?")
                .params(CHAMPION, limit)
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
