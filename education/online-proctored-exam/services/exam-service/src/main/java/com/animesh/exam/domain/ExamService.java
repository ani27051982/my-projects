// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.outbox.OutboxService;
import com.animesh.exam.repository.ExamRepository;
import com.animesh.exam.support.Caller;
import java.time.Clock;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class ExamService {
    private final ExamRepository repository;
    private final QuestionBankService banks;
    private final OutboxService outbox;
    private final Clock clock;

    public ExamService(ExamRepository repository, QuestionBankService banks, OutboxService outbox, Clock clock) {
        this.repository = repository;
        this.banks = banks;
        this.outbox = outbox;
        this.clock = clock;
    }

    @Transactional
    public ExamDocument create(String tenantId, ExamDraft draft) {
        check(draft);
        banks.copyFor(draft.draws(), tenantId); // an unknown or unsuitable bank is refused here already
        ExamDocument created = repository.insert(
                new ExamDocument(UUID.randomUUID().toString(), tenantId, draft, clock.instant()));
        outbox.enqueue("exam.draft.created.v1", created.getId(), tenantId,
                Map.of("exam_id", created.getId(), "version", created.getVersion()));
        return created;
    }

    /** From here on the exam never changes: it gets its own copy of the questions it draws from. */
    @Transactional
    public ExamDocument publish(String examId, String tenantId) {
        ExamDocument current = repository.findByIdAndTenant(examId, tenantId).orElseThrow(() -> new NotFound("exam"));
        if ("PUBLISHED".equals(current.getStatus())) return current;
        List<ExamDocument.Question> questions = new ArrayList<>(current.getQuestions());
        questions.addAll(banks.copyFor(current.getDraws(), tenantId));
        ExamDocument published = repository.publish(examId, tenantId, questions, clock.instant())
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

    private static void check(ExamDraft draft) {
        if (draft.questions().isEmpty() && draft.draws().isEmpty()) {
            throw new InvalidRequest("an exam must contain at least one question");
        }
        QuestionRules.check(draft.questions());
        if (draft.draws().stream().map(ExamDocument.Draw::bankId).distinct().count() < draft.draws().size()) {
            throw new InvalidRequest("an exam can draw from a question bank only once");
        }
        if (draft.opensAt() != null && draft.closesAt() != null && !draft.closesAt().isAfter(draft.opensAt())) {
            throw new InvalidRequest("closes_at must be later than opens_at");
        }
    }
}
