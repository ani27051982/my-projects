// Author: Animesh Kumar Dubey
package com.animesh.payments.saga;

import com.animesh.payments.config.CorridorProperties;
import com.animesh.payments.partner.PartnerProperties;
import com.animesh.payments.partner.PartnerResult;
import com.animesh.payments.payout.HeldResolution;
import com.animesh.payments.payout.PayoutStatus;
import dev.dbos.transact.DBOS;
import dev.dbos.transact.workflow.Workflow;
import java.time.Duration;
import java.util.List;
import java.util.Optional;
import org.springframework.stereotype.Service;

/**
 * The payout saga. Each step's result is saved in PostgreSQL, so a restart continues after the last
 * finished step. This class only decides what comes next; {@link PayoutSteps} does the work, and
 * every step there is safe to run twice.
 *
 * <p>The one rule that matters most: while it is unknown whether a partner paid, nothing is sent
 * anywhere. The partner is asked again and again, and in the end an operator finds out.
 */
@Service
public class PayoutWorkflow {
    /** Set as soon as there is something to tell the merchant: a final result or a check. */
    public static final String ANSWER = "answer";
    public static final String RESOLUTION = "resolution";
    private final PayoutSteps steps;
    private final DBOS dbos;
    private final int maxAttempts;
    private final List<Duration> statusChecks;
    private final Duration resolutionWait;

    public PayoutWorkflow(PayoutSteps steps, DBOS dbos, CorridorProperties properties, PartnerProperties partners) {
        this.steps = steps;
        this.dbos = dbos;
        this.maxAttempts = properties.routing().maxAttempts();
        this.statusChecks = partners.statusChecks();
        this.resolutionWait = properties.saga().resolutionWait();
    }

    /** Runs one payout to a final status. The workflow id is the payout id. */
    @Workflow(name = "payout")
    public String run(String payoutId) {
        for (int attemptNo = 1; attemptNo <= maxAttempts; attemptNo++) {
            AttemptPlan plan = steps.prepare(payoutId, attemptNo);
            if (plan.attemptId() == null) {
                return finish(payoutId, PayoutStatus.FAILED, plan.whyNot());
            }
            PartnerResult result = steps.send(plan.attemptId());
            if (!result.conclusive()) {
                result = findOut(payoutId, plan.attemptId());
            }
            steps.record(plan.attemptId(), result);
            if (result.status() == PartnerResult.Status.SETTLED) {
                return finish(payoutId, PayoutStatus.COMPLETED, null);
            }
            if (result.status() == PartnerResult.Status.HARD_FAILED) {
                return finish(payoutId, PayoutStatus.FAILED,
                        "Rejected by " + plan.partner() + ": " + result.reasonText());
            }
        }
        return finish(payoutId, PayoutStatus.FAILED, "Every attempt failed; no route accepted the payout");
    }

    private String finish(String payoutId, PayoutStatus status, String reason) {
        steps.finish(payoutId, status.name(), reason);
        dbos.setEvent(ANSWER, status.name());
        return status.name();
    }

    /** Asks the same partner until it says what happened, then hands over to an operator. */
    private PartnerResult findOut(String payoutId, String attemptId) {
        steps.checking(payoutId, attemptId);
        dbos.setEvent(ANSWER, PayoutStatus.CHECKING.name());
        for (Duration wait : statusChecks) {
            dbos.sleep(wait);
            PartnerResult answer = steps.askStatus(attemptId);
            if (answer.conclusive()) {
                steps.resumed(payoutId);
                return answer;
            }
        }
        steps.hold(payoutId);
        Optional<String> outcome = Optional.empty();
        while (outcome.isEmpty()) {
            outcome = dbos.recv(RESOLUTION, resolutionWait);
        }
        return HeldResolution.SETTLED.equals(outcome.get())
                ? steps.operatorSettled(payoutId)
                : new PartnerResult(PartnerResult.Status.HARD_FAILED, null, "an operator confirmed it was not paid", 0);
    }
}
