// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import java.util.Optional;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** ops.decision. The unique idempotency_key is the final guard against a double approval. */
@Repository
public class DecisionRepository {

    public record DecisionRow(String decisionId, String scenarioId, String optionId, String decidedBy,
                              String idempotencyKey, String outcome, String detail, String reason) {

        public DecisionRow(String decisionId, String scenarioId, String optionId, String decidedBy,
                           String idempotencyKey, String outcome, String detail) {
            this(decisionId, scenarioId, optionId, decidedBy, idempotencyKey, outcome, detail, null);
        }
    }

    private final JdbcClient jdbc;

    public DecisionRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    /** Throws DuplicateKeyException when the idempotency key was used already. */
    public void insert(DecisionRow d) {
        jdbc.sql("""
                        INSERT INTO ops.decision (decision_id, scenario_id, option_id, decided_by, idempotency_key,
                                                  outcome, detail, reason)
                        VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?)""")
                .params(d.decisionId(), d.scenarioId(), d.optionId(), d.decidedBy(), d.idempotencyKey(),
                        d.outcome(), d.detail(), d.reason())
                .update();
    }

    public Optional<DecisionRow> findByKey(String idempotencyKey) {
        return jdbc.sql("""
                        SELECT decision_id, scenario_id, option_id, decided_by, idempotency_key, outcome, detail::text,
                               reason
                        FROM ops.decision WHERE idempotency_key = ?""")
                .param(idempotencyKey)
                .query((rs, n) -> new DecisionRow(rs.getString(1), rs.getString(2), rs.getString(3), rs.getString(4),
                        rs.getString(5), rs.getString(6), rs.getString(7), rs.getString(8)))
                .optional();
    }
}
