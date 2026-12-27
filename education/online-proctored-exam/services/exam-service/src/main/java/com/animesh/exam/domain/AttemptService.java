// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.Forbidden;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.AttemptRepository;
import com.animesh.exam.repository.ExamRepository;
import java.security.SecureRandom;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * The attempt lifecycle. The server owns the clock: a save is accepted until the deadline plus a
 * short grace period for requests already on their way, and AttemptExpiryJob closes what is left open.
 */
@Service
public class AttemptService {
    private static final String STALE_SEQUENCE = "sequence must be greater than the last accepted sequence";
    private static final String ALREADY_SUBMITTED = "attempt is already submitted";

    private final AttemptRepository repository;
    private final ExamRepository exams;
    private final AccommodationService accommodations;
    private final MarkingService marking;
    private final OutboxService outbox;
    private final Clock clock;
    private final Duration saveGrace;
    private final SecureRandom random = new SecureRandom();

    public AttemptService(AttemptRepository repository, ExamRepository exams, AccommodationService accommodations,
            MarkingService marking, OutboxService outbox, Clock clock,
            @Value("${exam.attempt.save-grace:5s}") Duration saveGrace) {
        this.repository = repository;
        this.exams = exams;
        this.accommodations = accommodations;
        this.marking = marking;
        this.outbox = outbox;
        this.clock = clock;
        this.saveGrace = saveGrace;
    }

    /**
     * Starts an attempt, or returns the one that is already open, so that a page refresh or a second
     * browser tab continues the same exam and never restarts the timer.
     */
    @Transactional
    public AttemptDocument start(String examId, String tenantId, String studentId, String idempotencyKey) {
        List<AttemptDocument> previous = repository.findByExamAndStudent(examId, tenantId, studentId);
        Optional<AttemptDocument> sameKey = previous.stream()
                .filter(attempt -> attempt.getIdempotencyKey().equals(idempotencyKey)).findFirst();
        if (sameKey.isPresent()) return sameKey.get();

        ExamDocument exam = exams.findPublishedByIdAndTenant(examId, tenantId)
                .orElseThrow(() -> new NotFound("exam"));
        Instant now = clock.instant();
        Optional<AttemptDocument> open = previous.stream().filter(attempt -> attempt.isOpenAt(now)).findFirst();
        if (open.isPresent()) return open.get();
        if (previous.size() >= exam.getMaxAttempts()) {
            throw new Conflict("no attempts are left for this exam");
        }
        if (exam.getOpensAt() != null && now.isBefore(exam.getOpensAt())) {
            throw new Conflict("the exam opens at " + exam.getOpensAt());
        }
        if (exam.getClosesAt() != null && now.isAfter(exam.getClosesAt())) {
            throw new Conflict("the exam closed at " + exam.getClosesAt());
        }

        int extraTimePercent = accommodations.find(tenantId, examId, studentId)
                .map(AccommodationDocument::getExtraTimePercent).orElse(0);
        AttemptDocument inserted = repository.insert(new AttemptDocument(UUID.randomUUID().toString(), exam,
                studentId, idempotencyKey, previous.size() + 1, extraTimePercent, PaperMaker.draw(exam, random), now));
        outbox.enqueue("exam.attempt.started.v1", inserted.getId(), tenantId,
                Map.of("attempt_id", inserted.getId(), "exam_id", examId,
                        "exam_version", inserted.getExamVersion(), "attempt_number", inserted.getAttemptNumber(),
                        "expires_at", inserted.getExpiresAt().toString()));
        return inserted;
    }

    public AttemptDocument get(String attemptId, String tenantId, String studentId) {
        return ownedAttempt(attemptId, tenantId, studentId);
    }

    /** The student's own paper in its own order, without solutions. */
    public List<ExamDocument.Question> paper(AttemptDocument attempt) {
        return exams.findByIdAndTenant(attempt.getExamId(), attempt.getTenantId()).orElseThrow(() -> new NotFound("exam"))
                .questionsOf(attempt.getPaper()).stream().map(ExamDocument.Question::withoutSolution).toList();
    }

    public List<AttemptDocument> listOwn(String tenantId, String studentId) {
        return repository.findByStudent(tenantId, studentId);
    }

    /** One page, newest first. The next one starts after the last attempt of this one. */
    public List<AttemptDocument> listForExam(String examId, String tenantId, String afterAttemptId) {
        exams.findByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
        AttemptDocument after = afterAttemptId == null ? null
                : repository.findById(afterAttemptId, tenantId).orElseThrow(() -> new NotFound("attempt"));
        return repository.findByExam(examId, tenantId, after);
    }

    /** The attempt a student can continue after a refresh or a crash. */
    public AttemptDocument current(String examId, String tenantId, String studentId) {
        Instant now = clock.instant();
        return repository.findByExamAndStudent(examId, tenantId, studentId).stream()
                .filter(attempt -> attempt.isOpenAt(now)).findFirst()
                .orElseThrow(() -> new NotFound("open attempt"));
    }

    @Transactional
    public AttemptDocument saveAnswer(String attemptId, String tenantId, String studentId, String questionId,
            Object answer, long sequence) {
        AttemptDocument current = ownedAttempt(attemptId, tenantId, studentId);
        if (current.getStatus() != AttemptStatus.IN_PROGRESS) throw new Conflict(ALREADY_SUBMITTED);
        if (clock.instant().isAfter(current.getExpiresAt().plus(saveGrace))) {
            throw new Conflict("exam time is over");
        }
        if (isRepeatOfLastSave(current, questionId, answer, sequence)) return current;
        if (sequence <= current.getSequence()) throw new Conflict(STALE_SEQUENCE);
        ExamDocument exam = exams.findPublishedByIdAndTenant(current.getExamId(), tenantId)
                .orElseThrow(() -> new NotFound("exam"));
        AnswerValidator.validate(exam.questionsOf(current.getPaper()), questionId, answer);

        AttemptDocument saved = repository
                .saveAnswerIfSequenceAdvances(attemptId, tenantId, studentId, questionId, answer, sequence, clock.instant())
                .orElseThrow(() -> new Conflict(STALE_SEQUENCE));
        outbox.enqueue("exam.answer.saved.v1", saved.getId(), tenantId,
                Map.of("attempt_id", saved.getId(), "question_id", questionId, "sequence", sequence));
        return saved;
    }

    @Transactional
    public AttemptDocument submit(String attemptId, String tenantId, String studentId) {
        AttemptDocument current = ownedAttempt(attemptId, tenantId, studentId);
        if (current.getStatus() == AttemptStatus.SUBMITTED) return current;
        Instant now = clock.instant();
        SubmitReason reason = now.isBefore(current.getExpiresAt()) ? SubmitReason.STUDENT : SubmitReason.TIME_EXPIRED;
        return close(current, reason, now).orElseThrow(() -> new Conflict(ALREADY_SUBMITTED));
    }

    /** Submits what the student had saved when the time ran out. False if it was closed or got extra time meanwhile. */
    @Transactional
    public boolean closeExpired(String attemptId, String tenantId) {
        AttemptDocument attempt = repository.findById(attemptId, tenantId).orElseThrow(() -> new NotFound("attempt"));
        Instant now = clock.instant();
        if (!attempt.getExpiresAt().isBefore(now.minus(saveGrace))) return false;
        return close(attempt, SubmitReason.TIME_EXPIRED, now).isPresent();
    }

    public List<AttemptDocument> findExpired(int limit) {
        return repository.findOpenWithDeadlineBefore(clock.instant().minus(saveGrace), limit);
    }

    private Optional<AttemptDocument> close(AttemptDocument attempt, SubmitReason reason, Instant now) {
        ExamDocument exam = exams.findByIdAndTenant(attempt.getExamId(), attempt.getTenantId())
                .orElseThrow(() -> new NotFound("exam"));
        // Read inside this transaction: a save that lands in between makes MongoDB abort and the retry marks it too.
        Optional<AttemptDocument> submitted = repository.submitIfInProgress(attempt.getId(), attempt.getTenantId(),
                reason, marking.automaticMarks(exam.questionsOf(attempt.getPaper()), attempt.getAnswers(), now), now);
        submitted.ifPresent(closed -> outbox.enqueue("exam.attempt.submitted.v1", closed.getId(), closed.getTenantId(),
                Map.of("attempt_id", closed.getId(), "exam_id", closed.getExamId(),
                        "exam_version", closed.getExamVersion(), "answer_count", closed.getAnswers().size(),
                        "submit_reason", reason.name().toLowerCase())));
        return submitted;
    }

    /** A client that lost the response sends the same save again; that is a success, not a conflict. */
    private static boolean isRepeatOfLastSave(AttemptDocument current, String questionId, Object answer, long sequence) {
        return sequence == current.getSequence() && answer.equals(current.getAnswers().get(questionId));
    }

    private AttemptDocument ownedAttempt(String attemptId, String tenantId, String studentId) {
        AttemptDocument attempt = repository.findById(attemptId, tenantId).orElseThrow(() -> new NotFound("attempt"));
        if (!attempt.getStudentId().equals(studentId)) throw new Forbidden("attempt belongs to another student");
        return attempt;
    }
}
