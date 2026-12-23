// Author: Animesh Kumar Dubey
package com.animesh.commerce;

import static org.assertj.core.api.Assertions.assertThat;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

/** A database from the version before must keep its cases, decisions and documents. */
class MigrationTest {
    private static void migrate(EmbeddedPostgres postgres, String target) {
        Flyway.configure().dataSource(postgres.getPostgresDatabase()).schemas("commerce").defaultSchema("commerce")
                .target(target).load().migrate();
    }

    @Test
    void oldDataFitsTheNewTables() throws Exception {
        try (EmbeddedPostgres postgres = EmbeddedPostgres.start()) {
            migrate(postgres, "6");
            JdbcTemplate sql = new JdbcTemplate(postgres.getPostgresDatabase());
            for (String id : new String[] {"open", "decided"}) {
                sql.update("INSERT INTO commerce.disruption_case (id, tenant_id, disruption_type, summary, created_by, "
                        + "status, created_at) VALUES (?, 't', 'carrier_outage', 's', 'a', 'OPEN', now())", id);
            }
            sql.update("INSERT INTO commerce.approval_decision (id, case_id, tenant_id, maker_subject, checker_subject, "
                    + "decision, reason, decided_at) VALUES ('d', 'decided', 't', 'a', 'b', 'REJECTED', 'r', now())");
            for (int day = 1; day <= 2; day++) {
                sql.update("INSERT INTO commerce.knowledge_document VALUES (?, 't', 'policy', 'T', 'carrier_policy', "
                        + "'chunk', 'u', make_timestamptz(2026, 12, ?, 0, 0, 0))", "doc-" + day, day);
            }

            migrate(postgres, "latest");

            assertThat(sql.queryForList("SELECT id || ':' || status FROM commerce.disruption_case ORDER BY id", String.class))
                    .containsExactly("decided:DECIDED", "open:OPEN");
            assertThat(sql.queryForList("SELECT version || ':' || status FROM commerce.knowledge_document ORDER BY id",
                    String.class)).containsExactly("1:REPLACED", "2:ACTIVE");
            assertThat(sql.queryForObject("SELECT count(*) FROM commerce.training_example", Integer.class)).isZero();
        }
    }
}
