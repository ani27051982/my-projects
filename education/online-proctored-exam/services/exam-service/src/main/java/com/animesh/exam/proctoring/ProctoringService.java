// Author: Animesh Kumar Dubey
package com.animesh.exam.proctoring;

import com.animesh.exam.domain.AccommodationDocument;
import com.animesh.exam.domain.AccommodationService;
import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.AttemptService;
import com.animesh.exam.domain.AttemptStatus;
import com.animesh.exam.domain.ExamDocument;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.ExamRepository;
import com.animesh.exam.support.Caller;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.FindAndModifyOptions;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.data.mongodb.core.query.Update;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * Consent and measurements. The browser is the student's own, so its numbers are hints and not proof:
 * the server drops what was not agreed to, refuses impossible values and leaves every decision to a person.
 */
@Service
public class ProctoringService {
    /** Windows already on their way when the exam ends, or queued while offline, are still welcome. */
    static final Duration LATE_WINDOWS = Duration.ofMinutes(2);

    private final MongoTemplate mongo;
    private final AttemptService attempts;
    private final ExamRepository exams;
    private final AccommodationService accommodations;
    private final OutboxService outbox;
    private final Clock clock;
    private final ProctoringNotice notice;

    public ProctoringService(MongoTemplate mongo, AttemptService attempts, ExamRepository exams,
            AccommodationService accommodations, OutboxService outbox, Clock clock,
            @Value("${exam.proctoring.retention-days:30}") int retentionDays) {
        this.mongo = mongo;
        this.attempts = attempts;
        this.exams = exams;
        this.accommodations = accommodations;
        this.outbox = outbox;
        this.clock = clock;
        this.notice = ProctoringNotice.current(retentionDays);
    }

    public ProctoringNotice notice() { return notice; }

    @Transactional
    public ProctorSessionDocument consent(String attemptId, Caller student, ProctorSessionDocument.Consent consent) {
        if (!notice.version().equals(consent.noticeVersion())) {
            throw new InvalidRequest("the notice has changed; read version " + notice.version());
        }
        AttemptDocument attempt = attempts.get(attemptId, student.tenantId(), student.userId());
        Instant now = clock.instant();
        if (!attempt.isOpenAt(now)) throw new Conflict("the attempt is over");
        requireProctored(attempt);
        ProctorSessionDocument session = findSession(attemptId, student.tenantId())
                .orElseGet(() -> new ProctorSessionDocument(attempt, now, deleteAfter(now)));
        session.consent(consent, disabledSignals(attempt), now);
        return mongo.save(session);
    }

    @Transactional
    public ProctorSessionDocument withdraw(String attemptId, Caller student) {
        ProctorSessionDocument session = session(attemptId, student);
        session.withdraw();
        return mongo.save(session);
    }

    /** With what an accommodation has switched off since the student chose. */
    public ProctorSessionDocument session(String attemptId, Caller student) {
        AttemptDocument attempt = attempts.get(attemptId, student.tenantId(), student.userId());
        ProctorSessionDocument session = findSession(attemptId, student.tenantId())
                .orElseThrow(() -> new NotFound("proctoring session"));
        session.switchOff(disabledSignals(attempt));
        return session;
    }

    /** Returns the signals that may still be measured. */
    @Transactional
    public Set<ProctorSignal> receive(String attemptId, Caller student, int sequence, Instant startedAt, Measurements sent) {
        sent.validate();
        AttemptDocument attempt = attempts.get(attemptId, student.tenantId(), student.userId());
        ProctorSessionDocument session = session(attemptId, student);
        Instant now = clock.instant();
        requireStillAccepted(attempt, now);
        if (mongo.findById(ProctorWindowDocument.idFor(attemptId, sequence), ProctorWindowDocument.class) != null) {
            return session.activeSignals();
        }
        requirePlausible(session, sent, now);

        Measurements kept = sent.keepOnly(session.activeSignals());
        mongo.insert(new ProctorWindowDocument(session, sequence, startedAt, kept));
        ProctorSessionDocument updated = addToTotals(session, kept);
        outbox.enqueue("proctor.features.v1", attemptId, student.tenantId(), features(updated, sequence));
        return updated.activeSignals();
    }

    public Optional<ProctorSessionDocument> findSession(String attemptId, String tenantId) {
        return Optional.ofNullable(mongo.findById(attemptId, ProctorSessionDocument.class))
                .filter(session -> session.getTenantId().equals(tenantId));
    }

    public List<ProctorWindowDocument> timeline(String attemptId, String tenantId) {
        return mongo.find(Query.query(Criteria.where("tenantId").is(tenantId).and("attemptId").is(attemptId))
                .with(Sort.by("sequence")), ProctorWindowDocument.class);
    }

    /** An open case keeps its evidence; once it is settled the usual retention time starts. */
    public void holdEvidence(String attemptId) { setDeleteAfter(attemptId, null); }

    public void releaseEvidence(String attemptId) { setDeleteAfter(attemptId, deleteAfter(clock.instant())); }

    public Instant deleteAfter(Instant from) { return from.plus(Duration.ofDays(notice.retentionDays())); }

    private void setDeleteAfter(String attemptId, Instant deleteAfter) {
        Update update = deleteAfter == null ? new Update().unset("deleteAfter") : new Update().set("deleteAfter", deleteAfter);
        mongo.updateMulti(Query.query(Criteria.where("attemptId").is(attemptId)), update, ProctorWindowDocument.class);
        mongo.updateFirst(Query.query(Criteria.where("attemptId").is(attemptId)), update, ProctorSessionDocument.class);
    }

    private void requireProctored(AttemptDocument attempt) {
        ExamDocument exam = exams.findByIdAndTenant(attempt.getExamId(), attempt.getTenantId())
                .orElseThrow(() -> new NotFound("exam"));
        if (!exam.isProctored()) throw new Conflict("this exam is not proctored");
    }

    private List<ProctorSignal> disabledSignals(AttemptDocument attempt) {
        return accommodations.find(attempt.getTenantId(), attempt.getExamId(), attempt.getStudentId())
                .map(AccommodationDocument::getDisabledSignals).orElse(List.of());
    }

    private static void requireStillAccepted(AttemptDocument attempt, Instant now) {
        Instant end = attempt.getStatus() == AttemptStatus.SUBMITTED ? attempt.getSubmittedAt() : attempt.getExpiresAt();
        if (now.isAfter(end.plus(LATE_WINDOWS))) throw new Conflict("the attempt is over");
    }

    private static void requirePlausible(ProctorSessionDocument session, Measurements sent, Instant now) {
        double elapsed = Duration.between(session.getCreatedAt(), now).toSeconds() + 60.0;
        if (session.total("observed_seconds") + sent.durationSeconds() > elapsed) {
            throw new InvalidRequest("more time was measured than has passed");
        }
    }

    private ProctorSessionDocument addToTotals(ProctorSessionDocument session, Measurements kept) {
        Update update = new Update().inc("windowsReceived", 1).set("disabledSignals", session.getDisabledSignals())
                .inc("totals.observed_seconds", kept.durationSeconds())
                .max("totals.typing_rhythm_shift", kept.typingRhythmShift());
        Measurements.COUNTS.forEach(count -> update.inc("totals." + count.field(), count.value().applyAsDouble(kept)));
        Measurements.SECONDS.forEach(sum -> update.inc("totals." + sum.field(), sum.value().applyAsDouble(kept)));
        return mongo.findAndModify(Query.query(Criteria.where("attemptId").is(session.getAttemptId())), update,
                FindAndModifyOptions.options().returnNew(true), ProctorSessionDocument.class);
    }

    private static Map<String, Object> features(ProctorSessionDocument session, int sequence) {
        Map<String, Object> totals = new LinkedHashMap<>();
        totals.put("windows", session.getWindowsReceived());
        totals.put("observed_seconds", session.total("observed_seconds"));
        Measurements.COUNTS.forEach(count -> totals.put(count.field(), Math.round(session.total(count.field()))));
        Measurements.SECONDS.forEach(sum -> totals.put(sum.field(), session.total(sum.field())));
        totals.put("typing_rhythm_shift", session.total("typing_rhythm_shift"));
        return Map.of("attempt_id", session.getAttemptId(), "exam_id", session.getExamId(),
                "window_sequence", sequence,
                "active_signals", session.activeSignals().stream().map(ProctorSignal::wireName).toList(),
                "session", totals);
    }
}
