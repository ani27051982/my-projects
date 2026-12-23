// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import com.animesh.commerce.outbox.OutboxWriter;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Saves each change of a case together with the message that tells other systems about it. */
@Service
public class CaseService {
    private final DisruptionCaseRepository cases;
    private final ApprovalDecisionRepository decisions;
    private final CaseOutcomeRepository outcomes;
    private final OutboxWriter outbox;

    public CaseService(DisruptionCaseRepository cases, ApprovalDecisionRepository decisions,
                       CaseOutcomeRepository outcomes, OutboxWriter outbox) {
        this.cases = cases;
        this.decisions = decisions;
        this.outcomes = outcomes;
        this.outbox = outbox;
    }

    @Transactional
    public DisruptionCase open(DisruptionCase item) {
        DisruptionCase saved = cases.saveAndFlush(item);
        outbox.caseChanged(saved);
        return saved;
    }

    @Transactional
    public ApprovalDecision decide(DisruptionCase item, ApprovalDecision decision) {
        ApprovalDecision saved = decisions.saveAndFlush(decision);
        item.decided();
        outbox.caseChanged(cases.save(item));
        return saved;
    }

    @Transactional
    public CaseOutcome close(DisruptionCase item, CaseOutcome outcome) {
        CaseOutcome saved = outcomes.saveAndFlush(outcome);
        item.closed();
        outbox.caseChanged(cases.save(item));
        return saved;
    }
}
