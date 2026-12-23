// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import com.animesh.exam.domain.ApiExceptions.Conflict;
import com.animesh.exam.domain.ApiExceptions.InvalidRequest;
import com.animesh.exam.domain.ApiExceptions.NotFound;
import com.animesh.exam.repository.AttemptRepository;
import com.animesh.exam.repository.ExamRepository;
import java.time.Clock;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.stereotype.Service;

/** Marks and results. Proctoring signals and review outcomes never change a mark. */
@Service
public class MarkingService {
    private final AttemptRepository attempts;
    private final ExamRepository exams;
    private final Clock clock;

    public MarkingService(AttemptRepository attempts, ExamRepository exams, Clock clock) {
        this.attempts = attempts;
        this.exams = exams;
        this.clock = clock;
    }

    /** Multiple choice is marked at once, and so is a question left empty. Written answers wait for a person. */
    Map<String, Mark> automaticMarks(List<ExamDocument.Question> paper, Map<String, Object> answers, Instant now) {
        Map<String, Mark> marks = new LinkedHashMap<>();
        for (ExamDocument.Question question : paper) {
            Object answer = answers.get(question.id());
            if (answer == null || answer.toString().isBlank()) {
                marks.put(question.id(), Mark.automatic(0, now));
            } else if (question.isMultipleChoice()) {
                marks.put(question.id(), Mark.automatic(answer.equals(question.correctOption()) ? question.points() : 0, now));
            }
        }
        return marks;
    }

    public AttemptDocument mark(String attemptId, String tenantId, String markerId, String questionId, int points, String comment) {
        AttemptDocument attempt = attempts.findById(attemptId, tenantId).orElseThrow(() -> new NotFound("attempt"));
        ExamDocument.Question question = paperOf(attempt).stream().filter(item -> item.id().equals(questionId)).findFirst()
                .orElseThrow(() -> new InvalidRequest("question does not belong to this exam"));
        if (question.isMultipleChoice()) throw new InvalidRequest("multiple choice questions are marked automatically");
        if (points > question.points()) throw new InvalidRequest("this question is worth at most " + question.points());
        return attempts.saveMark(attemptId, tenantId, questionId,
                        new Mark(points, Mark.INSTRUCTOR, comment, markerId, clock.instant()))
                .orElseThrow(() -> new Conflict("attempt is not submitted yet"));
    }

    public Result result(AttemptDocument attempt) {
        List<ExamDocument.Question> paper = paperOf(attempt);
        boolean submitted = attempt.getStatus() == AttemptStatus.SUBMITTED;
        Map<String, Mark> marks = submitted ? attempt.getMarks() : Map.of();
        List<QuestionResult> questions = paper.stream()
                .map(question -> QuestionResult.of(question, marks.get(question.id()))).toList();
        boolean complete = submitted && questions.stream().allMatch(question -> question.points() != null);
        Integer score = complete ? questions.stream().mapToInt(QuestionResult::points).sum() : null;
        String status = !submitted ? "in_progress" : complete ? "final" : "awaiting_marking";
        return new Result(attempt.getId(), status, score,
                paper.stream().mapToInt(ExamDocument.Question::points).sum(), questions);
    }

    private List<ExamDocument.Question> paperOf(AttemptDocument attempt) {
        return exams.findByIdAndTenant(attempt.getExamId(), attempt.getTenantId())
                .orElseThrow(() -> new NotFound("exam")).questionsOf(attempt.getPaper());
    }

    public record Result(String attemptId, String status, Integer score, int maxScore, List<QuestionResult> questions) { }

    public record QuestionResult(String questionId, Integer points, int maxPoints, String markedBy, String comment) {
        static QuestionResult of(ExamDocument.Question question, Mark mark) {
            return mark == null
                    ? new QuestionResult(question.id(), null, question.points(), null, null)
                    : new QuestionResult(question.id(), mark.points(), question.points(), mark.markedBy(), mark.comment());
        }
    }
}
