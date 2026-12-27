// Author: Animesh Kumar Dubey
package dev.animesh.crewops.roster.outbox;

import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.roster.config.RosterProperties;
import dev.animesh.crewops.roster.repo.RosterRepository;
import dev.animesh.crewops.roster.repo.RosterRepository.OutboxRow;

/**
 * Publishes unsent outbox rows to Kafka in id order. Several replicas can poll, but an advisory lock
 * lets only one send at a time, so a later roster change never overtakes an earlier one; a failed send
 * stops the batch and the row is retried on the next poll (at-least-once delivery).
 */
@Component
public class OutboxRelay {

    private static final Logger log = LoggerFactory.getLogger(OutboxRelay.class);

    private final RosterRepository repo;
    private final KafkaTemplate<String, String> kafka;
    private final TransactionTemplate tx;
    private final RosterProperties props;
    private final Counter sent;
    private final Counter failed;

    public OutboxRelay(RosterRepository repo, KafkaTemplate<String, String> kafka, TransactionTemplate tx,
                       RosterProperties props, MeterRegistry meters) {
        this.repo = repo;
        this.kafka = kafka;
        this.tx = tx;
        this.props = props;
        this.sent = meters.counter("crewops.outbox.sent");
        this.failed = meters.counter("crewops.outbox.failed");
    }

    @Scheduled(fixedDelayString = "${crewops.roster.outbox.poll-ms:1000}")
    public void poll() {
        if (props.outbox().enabled()) {
            try {
                relay();
            } catch (DataAccessException | TransactionException e) {
                // PostgreSQL is unreachable; the rows are safe in the table and the next poll tries again.
                log.warn("outbox relay paused, database unavailable: {}", e.getMessage());
            }
        }
    }

    /** Sends one batch; returns how many rows were marked sent. */
    public int relay() {
        Integer count = tx.execute(status -> {
            if (!repo.lockRelay()) {
                return 0;
            }
            int done = 0;
            for (OutboxRow row : repo.unsent(props.outbox().batchSize())) {
                if (!send(row)) {
                    break;
                }
                repo.markSent(row.id());
                done++;
            }
            return done;
        });
        return count == null ? 0 : count;
    }

    private boolean send(OutboxRow row) {
        try {
            kafka.send(row.topic(), row.key(), row.payload())
                    .get(props.outbox().sendTimeout().toMillis(), TimeUnit.MILLISECONDS);
            sent.increment();
            return true;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            failed.increment();
            return false;
        } catch (ExecutionException | TimeoutException | RuntimeException e) {
            log.warn("outbox row {} not sent to {}; will retry", row.id(), row.topic(), e);
            failed.increment();
            return false;
        }
    }
}
