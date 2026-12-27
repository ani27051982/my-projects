// Author: Animesh Kumar Dubey
package com.animesh.exam.review;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.Forbidden;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.AttemptService;
import com.animesh.exam.domain.AttemptStatus;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.proctoring.ProctoringService;
import com.animesh.exam.repository.AttemptRepository;
import com.animesh.exam.support.Caller;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** People decide. A model can only put a case in the queue, and it never changes a mark. */
@Service
public class ReviewService {
    static final String NO_ACTION = "no_action";
    private static final int QUEUE_LIMIT = 100;
    private static final Logger log = LoggerFactory.getLogger(ReviewService.class);

    private final MongoTemplate mongo;
    private final AttemptRepository attempts;
    private final AttemptService attemptService;
    private final ProctoringService proctoring;
    private final OutboxService outbox;
    private final Clock clock;

    public ReviewService(MongoTemplate mongo, AttemptRepository attempts, AttemptService attemptService,
            ProctoringService proctoring, OutboxService outbox, Clock clock) {
        this.mongo = mongo;
        this.attempts = attempts;
        this.attemptService = attemptService;
        this.proctoring = proctoring;
        this.outbox = outbox;
        this.clock = clock;
    }

    /**
     * Keeps the strongest signal of an attempt and opens one case when the model asks for a person. The model
     * doesn't ask in the first two minutes, so a signal that asks counts for more than any that doesn't.
     */
    @Transactional
    public void applySignal(String tenantId, RiskSignal signal) {
        if (attempts.findById(signal.attemptId(), tenantId).isEmpty()) {
            log.warn("risk signal for an unknown attempt was dropped signalId={}", signal.signalId());
            return;
        }
        RiskAssessmentDocument known = mongo.findById(signal.attemptId(), RiskAssessmentDocument.class);
        if (known != null && !isStronger(signal, known.getSignal())) return;

        Optional<ReviewCaseDocument> existing = findByAttempt(signal.attemptId(), tenantId);
        boolean held = existing.map(review -> !isSettled(review)).orElse(signal.requiresHumanReview());
        mongo.save(new RiskAssessmentDocument(tenantId, signal, held ? null : proctoring.deleteAfter(clock.instant())));
        if (existing.isPresent()) {
            mongo.updateFirst(Query.query(Criteria.where("id").is(existing.get().getId()).and("status").is(ReviewStatus.OPEN)),
                    new Update().set("score", signal.score()), ReviewCaseDocument.class);
        } else if (signal.requiresHumanReview()) {
            insertCase(tenantId, signal.attemptId(), ReviewCaseDocument.FROM_MODEL, signal.score());
        }
    }

    /** A reviewer can open a case without a signal. There is at most one case for an attempt. */
    @Transactional
    public ReviewCaseDocument open(String tenantId, String attemptId) {
        attempts.findById(attemptId, tenantId).orElseThrow(() -> new NotFound("attempt"));
        return findByAttempt(attemptId, tenantId).orElseGet(() ->
                insertCase(tenantId, attemptId, ReviewCaseDocument.BY_HAND, findRisk(attemptId, tenantId).map(RiskSignal::score).orElse(null)));
    }

    public List<ReviewCaseDocument> list(String tenantId, ReviewStatus status) {
        Criteria criteria = Criteria.where("tenantId").is(tenantId);
        if (status != null) criteria = criteria.and("status").is(status);
        Sort highestScoreFirst = Sort.by(Sort.Order.desc("score"), Sort.Order.asc("createdAt"));
        return mongo.find(Query.query(criteria).with(highestScoreFirst).limit(QUEUE_LIMIT), ReviewCaseDocument.class);
    }

    public ReviewCaseDocument get(String caseId, String tenantId) {
        return Optional.ofNullable(mongo.findOne(byId(caseId, tenantId), ReviewCaseDocument.class))
                .orElseThrow(() -> new NotFound("review case"));
    }

    /** A case can be opened while its exam is still running. */
    public AttemptStatus attemptStatus(ReviewCaseDocument review) {
        return attempts.findById(review.getAttemptId(), review.getTenantId())
                .orElseThrow(() -> new NotFound("attempt")).getStatus();
    }

    public Optional<RiskSignal> findRisk(String attemptId, String tenantId) {
        return Optional.ofNullable(mongo.findById(attemptId, RiskAssessmentDocument.class))
                .filter(assessment -> assessment.getTenantId().equals(tenantId))
                .map(RiskAssessmentDocument::getSignal);
    }

    @Transactional
    public ReviewCaseDocument decide(String caseId, String tenantId, String reviewerId, String outcome, String reason) {
        ReviewCaseDocument review = get(caseId, tenantId);
        if (review.getStatus() != ReviewStatus.OPEN) throw new Conflict("review case has already been decided");
        // There is one decision for the whole attempt, so nothing may still be measured after it.
        if (attemptStatus(review) == AttemptStatus.IN_PROGRESS) {
            throw new Conflict("the exam is still running; decide when it has been submitted");
        }
        ReviewCaseDocument decided = change(review, new Update().set("status", ReviewStatus.DECIDED)
                .set("reviewerId", reviewerId).set("outcome", outcome).set("reason", reason)
                .set("decidedAt", clock.instant()));
        // Evidence stays available through the retention time, which is also the time to appeal.
        releaseEvidence(review.getAttemptId());
        outbox.enqueue("review.decision.recorded.v1", caseId, tenantId, Map.of("case_id", caseId,
                "attempt_id", review.getAttemptId(), "reviewer_id", reviewerId, "outcome", outcome));
        return decided;
    }

    /** What the student may see: nothing while the exam is still running, then the status and any decision. */
    public ReviewCaseDocument findForStudent(String attemptId, Caller student) {
        AttemptDocument attempt = attemptService.get(attemptId, student.tenantId(), student.userId());
        if (attempt.getStatus() == AttemptStatus.IN_PROGRESS) throw new NotFound("review");
        return findByAttempt(attemptId, student.tenantId()).orElseThrow(() -> new NotFound("review"));
    }

    @Transactional
    public ReviewCaseDocument appeal(String attemptId, Caller student, String statement) {
        ReviewCaseDocument review = findForStudent(attemptId, student);
        if (review.getStatus() != ReviewStatus.DECIDED) throw new Conflict("there is no decision to appeal");
        if (NO_ACTION.equals(review.getOutcome())) throw new Conflict("no action was taken, so there is nothing to appeal");
        ReviewCaseDocument appealed = change(review, new Update().set("status", ReviewStatus.APPEALED)
                .set("appeal", ReviewCaseDocument.Appeal.opened(statement, clock.instant())));
        holdEvidence(attemptId);
        outbox.enqueue("review.appeal.opened.v1", review.getId(), student.tenantId(),
                Map.of("case_id", review.getId(), "attempt_id", attemptId));
        return appealed;
    }

    @Transactional
    public ReviewCaseDocument decideAppeal(String caseId, String tenantId, String reviewerId, String outcome, String reason) {
        ReviewCaseDocument review = get(caseId, tenantId);
        if (review.getStatus() != ReviewStatus.APPEALED) throw new Conflict("this case has no open appeal");
        if (reviewerId.equals(review.getReviewerId())) {
            throw new Forbidden("an appeal needs a different reviewer from the first decision");
        }
        ReviewCaseDocument closed = change(review, new Update().set("status", ReviewStatus.CLOSED)
                .set("appeal", review.getAppeal().decided(reviewerId, outcome, reason, clock.instant())));
        releaseEvidence(review.getAttemptId());
        outbox.enqueue("review.appeal.decided.v1", caseId, tenantId, Map.of("case_id", caseId,
                "attempt_id", review.getAttemptId(), "reviewer_id", reviewerId, "outcome", outcome));
        return closed;
    }

    private ReviewCaseDocument insertCase(String tenantId, String attemptId, String source, Double score) {
        ReviewCaseDocument review = mongo.insert(new ReviewCaseDocument(UUID.randomUUID().toString(), tenantId,
                attemptId, source, score, clock.instant()));
        holdEvidence(attemptId);
        outbox.enqueue("review.case.opened.v1", review.getId(), tenantId,
                Map.of("case_id", review.getId(), "attempt_id", attemptId, "source", source));
        return review;
    }

    private Optional<ReviewCaseDocument> findByAttempt(String attemptId, String tenantId) {
        return Optional.ofNullable(mongo.findOne(Query.query(Criteria.where("tenantId").is(tenantId)
                .and("attemptId").is(attemptId)), ReviewCaseDocument.class));
    }

    /** Only from the status that was read, so that two reviewers can't both decide. */
    private ReviewCaseDocument change(ReviewCaseDocument review, Update update) {
        Query unchanged = Query.query(Criteria.where("id").is(review.getId()).and("tenantId").is(review.getTenantId())
                .and("status").is(review.getStatus()));
        return Optional.ofNullable(mongo.findAndModify(unchanged, update,
                        FindAndModifyOptions.options().returnNew(true), ReviewCaseDocument.class))
                .orElseThrow(() -> new Conflict("the case was changed by someone else"));
    }

    private void holdEvidence(String attemptId) {
        proctoring.holdEvidence(attemptId);
        setRiskDeleteAfter(attemptId, null);
    }

    private void releaseEvidence(String attemptId) {
        proctoring.releaseEvidence(attemptId);
        setRiskDeleteAfter(attemptId, proctoring.deleteAfter(clock.instant()));
    }

    private void setRiskDeleteAfter(String attemptId, Instant deleteAfter) {
        Update update = deleteAfter == null ? new Update().unset("deleteAfter") : new Update().set("deleteAfter", deleteAfter);
        mongo.updateFirst(Query.query(Criteria.where("attemptId").is(attemptId)), update, RiskAssessmentDocument.class);
    }

    private static boolean isStronger(RiskSignal signal, RiskSignal known) {
        if (signal.requiresHumanReview() != known.requiresHumanReview()) return signal.requiresHumanReview();
        return signal.score() > known.score();
    }

    private static boolean isSettled(ReviewCaseDocument review) {
        return review.getStatus() == ReviewStatus.DECIDED || review.getStatus() == ReviewStatus.CLOSED;
    }

    private static Query byId(String caseId, String tenantId) {
        return Query.query(Criteria.where("id").is(caseId).and("tenantId").is(tenantId));
    }
}
