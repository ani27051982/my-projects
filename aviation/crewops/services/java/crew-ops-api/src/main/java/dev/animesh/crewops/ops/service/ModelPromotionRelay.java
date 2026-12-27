// Author: Animesh Kumar Dubey
package dev.animesh.crewops.ops.service;

import java.util.List;
import java.util.Map;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionException;
import org.springframework.transaction.support.TransactionTemplate;

import dev.animesh.crewops.common.events.EventJson;
import dev.animesh.crewops.ops.domain.UnprocessableException;
import dev.animesh.crewops.ops.domain.UpstreamException;
import dev.animesh.crewops.ops.repo.ChangeRequestRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository;
import dev.animesh.crewops.ops.repo.OutboxRepository.OutboxRow;

/**
 * Moves MLflow's champion alias for approved promotions, in the order they were approved. The approval is
 * committed first, so the alias can never move without one. While MLflow is away the row waits and is tried
 * again (setting an alias twice does no harm); when MLflow refuses the version, the change request is marked
 * FAILED. Both ends are written to the audit chain; each promotion has a transaction of its own, because the
 * chain stays locked from an entry to the commit and approvals would wait for MLflow. Kafka events have a relay of their own, so an MLflow
 * outage does not hold them up.
 */
@Component
public class ModelPromotionRelay {

    /** What the approval leaves in the outbox. */
    record Promotion(String requestId, String model, String version, String approvedBy) {
    }

    private static final Logger log = LoggerFactory.getLogger(ModelPromotionRelay.class);

    private final OutboxRepository outbox;
    private final ModelRegistry models;
    private final ChangeRequestRepository requests;
    private final AuditLog audit;
    private final TransactionTemplate tx;

    public ModelPromotionRelay(OutboxRepository outbox, ModelRegistry models, ChangeRequestRepository requests,
                               AuditLog audit, TransactionTemplate tx) {
        this.outbox = outbox;
        this.models = models;
        this.requests = requests;
        this.audit = audit;
        this.tx = tx;
    }

    /** Queues a promotion; call it in the transaction of the approval. */
    public void queue(String requestId, String model, String version, String approvedBy) {
        outbox.insert(OutboxRepository.CHAMPION, model,
                EventJson.write(new Promotion(requestId, model, version, approvedBy)));
    }

    @Scheduled(fixedDelayString = "${crewops.ops.outbox.poll-ms:1000}")
    public void poll() {
        try {
            while (Boolean.TRUE.equals(tx.execute(status -> relayNext()))) {
                log.debug("model promotion relayed, looking for the next one");
            }
        } catch (DataAccessException | TransactionException e) {
            log.warn("model promotions paused, database unavailable: {}", e.getMessage());
        }
    }

    /** True when a promotion is done with and another one may wait. */
    private boolean relayNext() {
        if (!outbox.lockRelay("mlflow")) {
            return false;
        }
        List<OutboxRow> next = outbox.unsentPromotions(1);
        if (next.isEmpty()) {
            return false;
        }
        OutboxRow row = next.getFirst();
        Promotion p = EventJson.read(row.payload(), Promotion.class);
        Map<String, Object> detail = Map.of("model", p.model(), "version", p.version());
        try {
            models.promote(p.model(), p.version());
            audit.append(p.approvedBy(), "MODEL_PROMOTED", p.requestId(), detail);
        } catch (UnprocessableException e) {
            log.warn("promotion {} refused: {}", p.requestId(), e.getMessage());
            requests.failed(p.requestId());
            audit.append(p.approvedBy(), "MODEL_PROMOTION_FAILED", p.requestId(), detail);
        } catch (UpstreamException e) {
            log.warn("promotion {} waits for MLflow: {}", p.requestId(), e.getMessage());
            return false;
        }
        outbox.markSent(row.id());
        return true;
    }
}
