// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.api.ExamController.QuestionResponse;
import com.animesh.exam.domain.AccommodationService;
import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.AttemptService;
import com.animesh.exam.domain.Mark;
import com.animesh.exam.domain.MarkingService;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Positive;
import jakarta.validation.constraints.Size;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/v1")
public class AttemptController {
    private final AttemptService attempts;
    private final MarkingService marking;
    private final AccommodationService accommodations;
    private final TransactionRetry retry;
    private final Clock clock;

    public AttemptController(AttemptService attempts, MarkingService marking, AccommodationService accommodations,
            TransactionRetry retry, Clock clock) {
        this.attempts = attempts;
        this.marking = marking;
        this.accommodations = accommodations;
        this.retry = retry;
        this.clock = clock;
    }

    @PostMapping("/exams/{examId}/attempts")
    @ResponseStatus(HttpStatus.CREATED)
    public AttemptResponse start(Caller caller, @PathVariable String examId,
            @RequestHeader("Idempotency-Key") @Size(min = 8, max = 128) String idempotencyKey) {
        caller.requireStudent();
        AttemptDocument started = retry.execute(() -> attempts.start(examId, caller.tenantId(), caller.userId(), idempotencyKey));
        return respondWithPaper(accommodations.applyTo(started));
    }

    @GetMapping("/exams/{examId}/attempts/current")
    public AttemptResponse current(Caller caller, @PathVariable String examId) {
        caller.requireStudent();
        return respondWithPaper(accommodations.applyTo(attempts.current(examId, caller.tenantId(), caller.userId())));
    }

    @GetMapping("/exams/{examId}/attempts")
    public List<AttemptForMarking> listForExam(Caller caller, @PathVariable String examId,
            @RequestParam(required = false) String after) {
        caller.requireInstructor();
        return attempts.listForExam(examId, caller.tenantId(), after).stream()
                .map(attempt -> new AttemptForMarking(respond(attempt), MarkResponse.listOf(attempt.getMarks()))).toList();
    }

    @GetMapping("/attempts")
    public List<AttemptResponse> listOwn(Caller caller) {
        caller.requireStudent();
        return attempts.listOwn(caller.tenantId(), caller.userId()).stream().map(this::respond).toList();
    }

    @GetMapping("/attempts/{attemptId}")
    public AttemptResponse get(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return respondWithPaper(attempts.get(attemptId, caller.tenantId(), caller.userId()));
    }

    @PutMapping("/attempts/{attemptId}/answers")
    public AttemptResponse saveAnswer(Caller caller, @PathVariable String attemptId, @Valid @RequestBody SaveAnswerRequest request) {
        caller.requireStudent();
        return respond(retry.execute(() -> attempts.saveAnswer(attemptId, caller.tenantId(), caller.userId(),
                request.questionId(), request.answer(), request.sequence())));
    }

    @PostMapping("/attempts/{attemptId}/submit")
    public AttemptResponse submit(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return respond(retry.execute(() -> attempts.submit(attemptId, caller.tenantId(), caller.userId())));
    }

    @GetMapping("/attempts/{attemptId}/result")
    public MarkingService.Result result(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return marking.result(attempts.get(attemptId, caller.tenantId(), caller.userId()));
    }

    @PutMapping("/attempts/{attemptId}/marks")
    public MarkingService.Result mark(Caller caller, @PathVariable String attemptId, @Valid @RequestBody MarkRequest request) {
        caller.requireInstructor();
        return marking.result(marking.mark(attemptId, caller.tenantId(), caller.userId(), request.questionId(),
                request.points(), request.comment()));
    }

    private AttemptResponse respond(AttemptDocument attempt) { return AttemptResponse.from(attempt, null, clock.instant()); }

    /** With the questions, for the calls a browser makes to show the exam. */
    private AttemptResponse respondWithPaper(AttemptDocument attempt) {
        return AttemptResponse.from(attempt, attempts.paper(attempt).stream().map(QuestionResponse::from).toList(), clock.instant());
    }

    public record SaveAnswerRequest(@NotBlank @Pattern(regexp = "[A-Za-z0-9_-]{1,128}") String questionId,
            @NotNull Object answer, @NotNull @Positive Long sequence) { }

    public record MarkRequest(@NotBlank @Pattern(regexp = "[A-Za-z0-9_-]{1,128}") String questionId,
            @NotNull @Min(0) Integer points, @Size(max = 2000) String comment) { }

    public record MarkResponse(String questionId, int points, String markedBy, String comment) {
        static List<MarkResponse> listOf(Map<String, Mark> marks) {
            return marks.entrySet().stream().map(entry -> new MarkResponse(entry.getKey(), entry.getValue().points(),
                    entry.getValue().markedBy(), entry.getValue().comment())).toList();
        }
    }

    public record AttemptForMarking(@JsonUnwrapped AttemptResponse attempt, List<MarkResponse> marks) { }

    public record AttemptResponse(String attemptId, String examId, int examVersion, int attemptNumber, String studentId,
            String status, String submitReason, long sequence, Map<String, Object> answers, List<String> questionIds,
            @JsonInclude(JsonInclude.Include.NON_NULL) List<QuestionResponse> questions, Instant createdAt,
            Instant expiresAt, Instant submittedAt, Instant serverTime) {
        static AttemptResponse from(AttemptDocument attempt, List<QuestionResponse> questions, Instant now) {
            return new AttemptResponse(attempt.getId(), attempt.getExamId(), attempt.getExamVersion(),
                    attempt.getAttemptNumber(), attempt.getStudentId(), attempt.getStatus().name().toLowerCase(),
                    attempt.getSubmitReason() == null ? null : attempt.getSubmitReason().name().toLowerCase(),
                    attempt.getSequence(), attempt.getAnswers(),
                    attempt.getPaper().stream().map(AttemptDocument.PaperItem::questionId).toList(), questions, attempt.getCreatedAt(), attempt.getExpiresAt(),
                    attempt.getSubmittedAt(), now);
        }
    }
}
