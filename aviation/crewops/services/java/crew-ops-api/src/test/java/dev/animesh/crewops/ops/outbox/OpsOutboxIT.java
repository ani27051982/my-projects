// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.outbox;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.awaitility.Awaitility.await;

import java.time.Duration;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.transaction.support.TransactionTemplate;

import dev.animesh.crewops.common.events.Topics;
import dev.animesh.crewops.ops.service.RecoveryRequestPublisher;
import dev.animesh.crewops.ops.support.IntegrationTestBase;
import dev.animesh.crewops.ops.support.TopicProbe;

/** The crew-ops-api outbox: an event exists only if its transaction committed, then it reaches Kafka. */
class OpsOutboxIT extends IntegrationTestBase {

    @Autowired
    RecoveryRequestPublisher publisher;

    @Autowired
    TransactionTemplate tx;

    @Autowired
    OutboxEventSink sink;

    @Test
    void aRolledBackApprovalLeavesNoEventAndACommittedOneIsPublished() {
        String rolledBack = "rs-rollback-" + System.nanoTime();
        String committed = "rs-commit-" + System.nanoTime();
        tx.executeWithoutResult(status -> {
            publisher.rulesChanged(rolledBack, 3, "rita");
            status.setRollbackOnly();
        });
        tx.executeWithoutResult(status -> publisher.rulesChanged(committed, 3, "rita"));

        assertThat(count("SELECT count(*) FROM ops.outbox_event WHERE payload::jsonb->>'rule_set_id' = ?", rolledBack)).isZero();
        try (TopicProbe probe = new TopicProbe(KAFKA.getBootstrapServers(), Topics.RULES_CHANGED)) {
            probe.await(1, v -> v.contains(committed));
        }
        await().atMost(Duration.ofSeconds(10)).until(() -> count(
                "SELECT count(*) FROM ops.outbox_event WHERE payload::jsonb->>'rule_set_id' = ? AND sent_at IS NOT NULL",
                committed) == 1);
    }

    @Test
    void theOutboxRefusesWritesOutsideATransaction() {
        assertThatThrownBy(() -> sink.send(Topics.RULES_CHANGED, "k", "{}")).isInstanceOf(IllegalStateException.class);
    }
}
