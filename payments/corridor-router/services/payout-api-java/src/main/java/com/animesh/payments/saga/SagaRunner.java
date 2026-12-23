// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.payout.HeldResolution;
import com.animesh.payments.payout.HeldResolutionRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutRepository;
import com.animesh.payments.payout.PayoutStatus;
import dev.dbos.transact.DBOS;
import dev.dbos.transact.StartWorkflowOptions;
import dev.dbos.transact.workflow.WorkflowState;
import dev.dbos.transact.workflow.WorkflowStatus;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * Starts payout sagas and picks up the ones that were left behind. A replica that restarts under
 * the same name continues its own sagas by itself. The sweep covers the rest: a replica that never
 * came back, and a service that stopped between saving a payout and starting its saga.
 */
@Component
public class SagaRunner {
    private static final Logger LOG = LoggerFactory.getLogger(SagaRunner.class);
    static final List<PayoutStatus> MOVING = List.of(PayoutStatus.PROCESSING, PayoutStatus.CHECKING);
    private final DBOS dbos;
    private final PayoutWorkflow workflow;
    private final PayoutRepository payouts;
    private final HeldResolutionRepository resolutions;
    private final CorridorProperties.Saga settings;
    private final Clock clock;

    public SagaRunner(DBOS dbos, PayoutWorkflow workflow, PayoutRepository payouts,
            HeldResolutionRepository resolutions, CorridorProperties properties, Clock clock) {
        this.dbos = dbos;
        this.workflow = workflow;
        this.payouts = payouts;
        this.resolutions = resolutions;
        this.settings = properties.saga();
        this.clock = clock;
    }

    /** Starts the saga; starting it twice changes nothing, because the payout id is its id. */
    public void start(UUID payoutId) {
        String id = payoutId.toString();
        dbos.startWorkflow(() -> workflow.run(id), new StartWorkflowOptions(id));
    }

    /** Waits a little for something to tell the merchant. */
    public void awaitAnswer(UUID payoutId) {
        dbos.getEvent(payoutId.toString(), PayoutWorkflow.ANSWER, settings.answerWithin());
    }

    /** Passes an operator's finding on to the waiting saga. Sending it twice changes nothing. */
    public void resolve(HeldResolution resolution) {
        String id = resolution.getId().toString();
        dbos.send(id, resolution.getOutcome(), PayoutWorkflow.RESOLUTION, "resolution-" + id);
    }

    /** Picks up payouts that nobody has touched for a while. Returns how many there were. */
    public int sweep() {
        Instant before = clock.instant().minus(settings.staleAfter());
        List<Payout> left = payouts.findTop100ByStatusInAndUpdatedAtBeforeOrderByUpdatedAt(MOVING, before);
        left.forEach(payout -> pickUp(payout.getId()));
        List<HeldResolution> answered = payouts.findTop100ByStatusOrderByUpdatedAt(PayoutStatus.HELD).stream()
                .flatMap(payout -> resolutions.findById(payout.getId()).stream())
                .filter(resolution -> resolution.getResolvedAt().isBefore(before)).toList();
        answered.forEach(resolution -> {
            pickUp(resolution.getId());
            resolve(resolution);
        });
        return left.size() + answered.size();
    }

    private void pickUp(UUID payoutId) {
        String id = payoutId.toString();
        Optional<WorkflowState> state = dbos.getWorkflowStatus(id).map(WorkflowStatus::status);
        LOG.warn("Picking up payout {}, whose saga is {}", id, state.map(Enum::name).orElse("missing"));
        if (state.isEmpty()) {
            start(payoutId);
        } else if (state.get().isTerminal()) {
            // It broke for good. Every step looks at the stored data first, so it can start afresh.
            dbos.deleteWorkflow(id);
            start(payoutId);
        } else {
            dbos.resumeWorkflow(id);
        }
    }
}
