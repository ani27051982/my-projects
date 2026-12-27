// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.outbox;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.dao.DataAccessException;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;

import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;

import dev.animesh.crewops.ops.repo.OutboxRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository.OutboxRow;
import dev.animesh.crewops.ops.service.EventSink;
import dev.animesh.crewops.ops.service.KafkaEventSink;

/**
 * Publishes unsent ops.outbox_event rows to Kafka in id order. Replicas can poll together, but an
 * advisory lock lets only one send at a time, so events keep their order; a failed send stops the batch
 * and the row is tried again on the next poll (at-least-once: a consumer may see an event twice).
 */
@Component
public class OpsOutboxRelay {

    private static final Logger log = LoggerFactory.getLogger(OpsOutboxRelay.class);

    private final OutboxRepository outbox;
    private final EventSink kafka;
    private final TransactionTemplate tx;
    private final OutboxProperties props;
    private final Counter sent;
    private final Counter failed;

    @Autowired
    public OpsOutboxRelay(OutboxRepository outbox, KafkaTemplate<String, String> kafka, TransactionTemplate tx,
                          OutboxProperties props, MeterRegistry meters) {
        this(outbox, new KafkaEventSink(kafka, props.sendTimeout()), tx, props, meters);
    }

    OpsOutboxRelay(OutboxRepository outbox, EventSink kafka, TransactionTemplate tx, OutboxProperties props,
                   MeterRegistry meters) {
        this.outbox = outbox;
        this.kafka = kafka;
        this.tx = tx;
        this.props = props;
        this.sent = meters.counter("crewops.outbox.sent", "service", "crew-ops-api");
        this.failed = meters.counter("crewops.outbox.failed", "service", "crew-ops-api");
        Gauge.builder("crewops.outbox.unsent", outbox, OutboxRepository::unsent).tag("service", "crew-ops-api")
                .register(meters);
    }

    @Scheduled(fixedDelayString = "${crewops.ops.outbox.poll-ms:1000}")
    public void poll() {
        if (props.enabled()) {
            try {
                relay();
            } catch (DataAccessException | TransactionException e) {
                // PostgreSQL is unreachable; the rows are safe in the table and the next poll tries again.
                log.warn("outbox relay paused, database unavailable: {}", e.getMessage());
            }
        }
    }

    /** Publishes one batch; returns how many rows were marked sent. */
    public int relay() {
        Integer count = tx.execute(status -> {
            if (!outbox.lockRelay("kafka")) {
                return 0;
            }
            int done = 0;
            for (OutboxRow row : outbox.unsentEvents(props.batchSize())) {
                try {
                    kafka.send(row.topic(), row.key(), row.payload());
                } catch (RuntimeException e) {
                    log.warn("outbox row {} not sent to {}; will retry: {}", row.id(), row.topic(), e.getMessage());
                    failed.increment();
                    break;
                }
                outbox.markSent(row.id());
                sent.increment();
                done++;
            }
            return done;
        });
        return count == null ? 0 : count;
    }
}
