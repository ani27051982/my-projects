// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.proctoring.ProctorSignal;
import com.animesh.exam.repository.AttemptRepository;
import com.animesh.exam.repository.ExamRepository;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.domain.Sort;
import org.springframework.data.mongodb.core.MongoTemplate;
import org.springframework.data.mongodb.core.query.Criteria;
import org.springframework.data.mongodb.core.query.Query;
import org.springframework.stereotype.Service;

@Service
public class AccommodationService {
    private final MongoTemplate mongo;
    private final ExamRepository exams;
    private final AttemptRepository attempts;
    private final Clock clock;

    public AccommodationService(MongoTemplate mongo, ExamRepository exams, AttemptRepository attempts, Clock clock) {
        this.mongo = mongo;
        this.exams = exams;
        this.attempts = attempts;
        this.clock = clock;
    }

    /**
     * Extra time also counts for an attempt that is open now. Its deadline can only move back, never forward.
     * No transaction around it: whoever starts from here on finds the accommodation, and whoever started before is
     * found here. A start that is just on its way looks again when it is done, see {@link #applyTo}. So does the
     * student's page when it is loaded again, in case this breaks off between the two.
     */
    public AccommodationDocument save(String tenantId, String examId, String studentId, int extraTimePercent,
            List<ProctorSignal> disabledSignals) {
        ExamDocument exam = requireExam(tenantId, examId);
        if (disabledSignals.contains(ProctorSignal.BROWSER)) {
            throw new InvalidRequest("only camera, microphone and keystrokes can be switched off");
        }
        AccommodationDocument saved =
                mongo.save(new AccommodationDocument(tenantId, examId, studentId, extraTimePercent, disabledSignals));
        Instant now = clock.instant();
        attempts.findByExamAndStudent(examId, tenantId, studentId).stream().filter(attempt -> attempt.isOpenAt(now))
                .forEach(attempt -> attempts.extendDeadline(attempt.getId(), tenantId,
                        AttemptDocument.deadline(exam, attempt.getCreatedAt(), extraTimePercent)));
        return saved;
    }

    /** Gives an open attempt the extra time that was saved after it had read the accommodation. */
    public AttemptDocument applyTo(AttemptDocument attempt) {
        Optional<AccommodationDocument> latest = find(attempt.getTenantId(), attempt.getExamId(), attempt.getStudentId());
        if (latest.isEmpty() || !attempt.isOpenAt(clock.instant())) return attempt;
        attempts.extendDeadline(attempt.getId(), attempt.getTenantId(), AttemptDocument.deadline(
                requireExam(attempt.getTenantId(), attempt.getExamId()), attempt.getCreatedAt(), latest.get().getExtraTimePercent()));
        return attempts.findById(attempt.getId(), attempt.getTenantId()).orElseThrow(() -> new NotFound("attempt"));
    }

    public List<AccommodationDocument> list(String tenantId, String examId) {
        requireExam(tenantId, examId);
        return mongo.find(Query.query(Criteria.where("tenantId").is(tenantId).and("examId").is(examId))
                .with(Sort.by("studentId")), AccommodationDocument.class);
    }

    public Optional<AccommodationDocument> find(String tenantId, String examId, String studentId) {
        return Optional.ofNullable(mongo.findById(AccommodationDocument.idFor(tenantId, examId, studentId),
                AccommodationDocument.class));
    }

    private ExamDocument requireExam(String tenantId, String examId) {
        return exams.findByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
    }
}
