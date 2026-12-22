// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.proctoring.ProctorSignal;
import com.animesh.exam.repository.ExamRepository;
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

    public AccommodationService(MongoTemplate mongo, ExamRepository exams) {
        this.mongo = mongo;
        this.exams = exams;
    }

    public AccommodationDocument save(String tenantId, String examId, String studentId, int extraTimePercent,
            List<ProctorSignal> disabledSignals) {
        requireExam(tenantId, examId);
        if (disabledSignals.contains(ProctorSignal.BROWSER)) {
            throw new InvalidRequest("only camera, microphone and keystrokes can be switched off");
        }
        return mongo.save(new AccommodationDocument(tenantId, examId, studentId, extraTimePercent, disabledSignals));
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

    private void requireExam(String tenantId, String examId) {
        exams.findByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
    }
}
