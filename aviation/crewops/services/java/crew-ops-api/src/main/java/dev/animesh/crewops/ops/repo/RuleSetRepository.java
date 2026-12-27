// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.repo;

import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.stereotype.Repository;

/** roster.duty_rule_set, which roster-service owns; read here, never written (contracts/database.sql). */
@Repository
public class RuleSetRepository {

    private final JdbcClient jdbc;

    public RuleSetRepository(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public boolean stored(String ruleSetId, int version) {
        return jdbc.sql("SELECT count(*) FROM roster.duty_rule_set WHERE rule_set_id = ? AND version = ?")
                .params(ruleSetId, version).query(Long.class).single() > 0;
    }
}
