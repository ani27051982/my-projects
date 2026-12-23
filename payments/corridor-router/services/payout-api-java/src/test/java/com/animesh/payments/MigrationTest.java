// Author: Animesh Kumar Dubey
package com.animesh.payments;

import static org.assertj.core.api.Assertions.assertThat;

import io.zonky.test.db.postgres.embedded.EmbeddedPostgres;
import java.util.Map;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;

/** An existing database with payouts and waiting webhooks must survive the move to the outbox. */
class MigrationTest {
    private static Flyway flyway(EmbeddedPostgres postgres, String target) {
        return Flyway.configure().dataSource(postgres.getPostgresDatabase()).schemas("payouts")
                .defaultSchema("payouts").target(target).load();
    }

    @Test
    void oldPayoutsAndWaitingWebhooksAreKept() throws Exception {
        try (EmbeddedPostgres postgres = EmbeddedPostgres.start()) {
            flyway(postgres, "2").migrate();
            JdbcTemplate sql = new JdbcTemplate(postgres.getPostgresDatabase());
            String payout = "11111111-2222-3333-4444-555555555555";
            sql.execute("INSERT INTO payouts.payout (id, merchant_id, idempotency_key, request_hash, amount, "
                    + "source_currency, target_currency, corridor, merchant_tier, beneficiary_name, "
                    + "beneficiary_account, status, created_at, updated_at) VALUES ('" + payout + "', 'm', 'k', 'h', 5, "
                    + "'INR', 'EUR', 'INR-EUR', 'GOLD', 'A', 'B', 'COMPLETED', now(), now())");
            sql.execute("INSERT INTO payouts.route_decision VALUES ('" + payout + "', '" + payout
                    + "', 1, 'v', 'bandit', 'atlas-swift', '{}', false, now())");
            sql.execute("INSERT INTO payouts.attempt (id, payout_id, decision_id, attempt_no, route_id, status, "
                    + "latency_ms, fee_amount, created_at) VALUES ('" + payout + "', '" + payout + "', '" + payout
                    + "', 1, 'atlas-swift', 'SETTLED', 5, 1, now())");
            for (String status : new String[] {"PENDING", "DELIVERED"}) {
                sql.update("INSERT INTO payouts.webhook_delivery (id, payout_id, merchant_id, url, event_type, "
                        + "payload, status, attempts, next_attempt_at, created_at) VALUES (gen_random_uuid(), "
                        + "?::uuid, 'm', 'https://x.example/h', 'payout.finished', '{\"a\":1}', ?, 2, now(), now())",
                        payout, status);
            }

            flyway(postgres, "latest").migrate();

            assertThat(sql.queryForObject("SELECT message_id FROM payouts.attempt", String.class))
                    .isEqualTo("MSG-11111111-1");
            Map<String, Object> moved = sql.queryForMap("SELECT * FROM payouts.outbox_event");
            assertThat(moved).containsEntry("channel", "WEBHOOK").containsEntry("destination", "https://x.example/h")
                    .containsEntry("attempts", 2).containsEntry("payload", "{\"a\":1}");
            assertThat(sql.queryForList("SELECT status FROM payouts.webhook_delivery ORDER BY status", String.class))
                    .containsExactly("DELIVERED", "MOVED");
        }
    }
}
