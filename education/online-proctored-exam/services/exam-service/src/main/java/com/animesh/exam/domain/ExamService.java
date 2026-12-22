// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.ExamRepository;
import com.animesh.exam.support.Caller;
import java.time.Clock;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class ExamService {
    private final ExamRepository repository;
    private final OutboxService outbox;
    private final Clock clock;

    public ExamService(ExamRepository repository, OutboxService outbox, Clock clock) {
        this.repository = repository;
        this.outbox = outbox;
        this.clock = clock;
    }

    @Transactional
    public ExamDocument create(String tenantId, String title, String description, int durationMinutes,
            int maxAttempts, boolean proctored, List<ExamDocument.Question> questions) {
        checkQuestions(questions);
        ExamDocument created = repository.insert(new ExamDocument(UUID.randomUUID().toString(), tenantId, title,
                description, durationMinutes, maxAttempts, proctored, questions, clock.instant()));
        outbox.enqueue("exam.draft.created.v1", created.getId(), tenantId,
                Map.of("exam_id", created.getId(), "version", created.getVersion()));
        return created;
    }

    @Transactional
    public ExamDocument publish(String examId, String tenantId) {
        ExamDocument current = repository.findByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
        if ("PUBLISHED".equals(current.getStatus())) return current;
        ExamDocument published = repository.publish(examId, tenantId, clock.instant())
                .orElseThrow(() -> new Conflict("exam changed while publishing"));
        outbox.enqueue("exam.published.v1", published.getId(), tenantId,
                Map.of("exam_id", published.getId(), "version", published.getVersion()));
        return published;
    }

    public ExamDocument getPublished(String examId, String tenantId) {
        return repository.findPublishedByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
    }

    /** Staff see drafts too; students see published exams only. */
    public ExamDocument get(String examId, Caller caller) {
        if (caller.isStudent()) return getPublished(examId, caller.tenantId());
        return repository.findByIdAndTenant(examId, caller.tenantId()).orElseThrow(() -> new NotFound("exam"));
    }

    public List<ExamDocument> list(Caller caller) {
        return repository.findByTenant(caller.tenantId(), caller.isStudent());
    }

    private static void checkQuestions(List<ExamDocument.Question> questions) {
        if (questions == null || questions.isEmpty()) {
            throw new InvalidRequest("an exam must contain at least one question");
        }
        Set<String> ids = new HashSet<>();
        for (ExamDocument.Question question : questions) {
            if (!ids.add(question.id())) {
                throw new InvalidRequest("question ids must be unique: " + question.id());
            }
            if (question.isMultipleChoice()) checkOptions(question);
        }
    }

    private static void checkOptions(ExamDocument.Question question) {
        if (new HashSet<>(question.options()).size() < 2) {
            throw new InvalidRequest("a multiple choice question needs at least two different options");
        }
        if (!question.options().contains(question.correctOption())) {
            throw new InvalidRequest("correct_option must be one of the options of question " + question.id());
        }
    }
}
