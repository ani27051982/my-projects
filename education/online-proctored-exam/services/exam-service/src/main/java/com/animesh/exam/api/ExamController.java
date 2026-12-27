// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.domain.AccommodationDocument;
import com.animesh.exam.domain.AccommodationService;
import com.animesh.exam.domain.ExamDocument;
import com.animesh.exam.domain.ExamDraft;
import com.animesh.exam.domain.ExamService;
import com.animesh.exam.proctoring.ProctorSignal;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import com.fasterxml.jackson.annotation.JsonInclude;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/v1/exams")
public class ExamController {
    private final ExamService exams;
    private final AccommodationService accommodations;
    private final TransactionRetry retry;
    private final Clock clock;

    public ExamController(ExamService exams, AccommodationService accommodations, TransactionRetry retry, Clock clock) {
        this.clock = clock;
        this.exams = exams;
        this.accommodations = accommodations;
        this.retry = retry;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    public ExamResponse create(Caller caller, @Valid @RequestBody CreateExamRequest request) {
        caller.requireInstructor();
        return ExamResponse.forStaff(exams.create(caller.tenantId(), request.toDraft()));
    }

    @PostMapping("/{examId}/publish")
    public ExamResponse publish(Caller caller, @PathVariable String examId) {
        caller.requireInstructor();
        return ExamResponse.forStaff(retry.execute(() -> exams.publish(examId, caller.tenantId())));
    }

    @GetMapping
    public List<ExamSummary> list(Caller caller) {
        Instant now = clock.instant();
        return exams.list(caller).stream().map(exam -> ExamSummary.from(exam, now)).toList();
    }

    @GetMapping("/{examId}")
    public ExamResponse get(Caller caller, @PathVariable String examId) {
        ExamDocument exam = exams.get(examId, caller);
        return caller.isStudent() ? ExamResponse.forStudent(exam) : ExamResponse.forStaff(exam);
    }

    @PutMapping("/{examId}/accommodations/{studentId}")
    public AccommodationResponse saveAccommodation(Caller caller, @PathVariable String examId,
            @PathVariable String studentId, @Valid @RequestBody AccommodationRequest request) {
        caller.requireInstructor();
        return AccommodationResponse.from(retry.execute(() -> accommodations.save(caller.tenantId(), examId, studentId,
                request.extraTimePercent(), request.disabledSignals() == null ? List.of() : request.disabledSignals())));
    }

    @GetMapping("/{examId}/accommodations")
    public List<AccommodationResponse> listAccommodations(Caller caller, @PathVariable String examId) {
        caller.requireInstructor();
        return accommodations.list(caller.tenantId(), examId).stream().map(AccommodationResponse::from).toList();
    }

    public record CreateExamRequest(@NotBlank @Size(max = 200) String title, @Size(max = 2000) String description,
            @NotNull @Min(1) @Max(600) Integer durationMinutes, @Min(1) @Max(10) Integer maxAttempts, Boolean proctored,
            @Size(max = 200) List<@Valid @NotNull QuestionRequest> questions,
            @Size(max = 20) List<@Valid @NotNull DrawRequest> draws, Boolean shuffleQuestions, Boolean shuffleOptions,
            Instant opensAt, Instant closesAt) {
        ExamDraft toDraft() {
            return new ExamDraft(title, description, durationMinutes, maxAttempts == null ? 1 : maxAttempts,
                    proctored == null || proctored,
                    questions == null ? List.of() : questions.stream().map(QuestionRequest::toQuestion).toList(),
                    draws == null ? List.of() : draws.stream().map(draw -> new ExamDocument.Draw(draw.bankId(), draw.count())).toList(),
                    Boolean.TRUE.equals(shuffleQuestions), Boolean.TRUE.equals(shuffleOptions), opensAt, closesAt);
        }
    }

    public record DrawRequest(@NotBlank String bankId, @NotNull @Min(1) @Max(200) Integer count) { }

    public record QuestionRequest(@NotBlank @Pattern(regexp = "[A-Za-z0-9_-]{1,64}") String id,
            @NotBlank @Size(max = 5000) String prompt,
            @NotBlank @Pattern(regexp = "multiple_choice|short_text") String type,
            @Size(max = 20) List<@NotBlank @Size(max = 500) String> options,
            @NotNull @Min(1) @Max(1000) Integer points, String correctOption) {
        ExamDocument.Question toQuestion() {
            boolean multipleChoice = "multiple_choice".equals(type);
            return new ExamDocument.Question(id, prompt, type, multipleChoice ? options : List.of(), points,
                    multipleChoice ? correctOption : null, null);
        }
    }

    public record AccommodationRequest(@NotNull @Min(0) @Max(200) Integer extraTimePercent,
            List<@NotNull ProctorSignal> disabledSignals) { }

    public record AccommodationResponse(String studentId, int extraTimePercent, List<ProctorSignal> disabledSignals) {
        static AccommodationResponse from(AccommodationDocument saved) {
            return new AccommodationResponse(saved.getStudentId(), saved.getExtraTimePercent(), saved.getDisabledSignals());
        }
    }

    public record ExamSummary(String examId, String title, String description, int durationMinutes, int maxAttempts,
            boolean proctored, int questionCount, Instant opensAt, Instant closesAt, String status, int version,
            Instant serverTime) {
        static ExamSummary from(ExamDocument exam, Instant now) {
            return new ExamSummary(exam.getId(), exam.getTitle(), exam.getDescription(), exam.getDurationMinutes(),
                    exam.getMaxAttempts(), exam.isProctored(), exam.paperLength(), exam.getOpensAt(), exam.getClosesAt(),
                    exam.getStatus().toLowerCase(), exam.getVersion(), now);
        }
    }

    public record QuestionResponse(String id, String prompt, String type, List<String> options, int points,
            @JsonInclude(JsonInclude.Include.NON_NULL) String correctOption,
            @JsonInclude(JsonInclude.Include.NON_NULL) String bankId) {
        static QuestionResponse from(ExamDocument.Question question) {
            return new QuestionResponse(question.id(), question.prompt(), question.type(), question.options(),
                    question.points(), question.correctOption(), question.bankId());
        }
    }

    public record ExamResponse(String examId, String title, String description, int durationMinutes, int maxAttempts,
            boolean proctored, int questionCount, List<QuestionResponse> questions, List<ExamDocument.Draw> draws,
            boolean shuffleQuestions, boolean shuffleOptions, Instant opensAt, Instant closesAt, String status,
            int version, Instant publishedAt) {
        static ExamResponse forStaff(ExamDocument exam) { return of(exam, exam.getQuestions()); }

        /** Without questions: a student sees their own paper once the attempt has started, not before. */
        static ExamResponse forStudent(ExamDocument exam) { return of(exam, List.of()); }

        private static ExamResponse of(ExamDocument exam, List<ExamDocument.Question> questions) {
            return new ExamResponse(exam.getId(), exam.getTitle(), exam.getDescription(), exam.getDurationMinutes(),
                    exam.getMaxAttempts(), exam.isProctored(), exam.paperLength(),
                    questions.stream().map(QuestionResponse::from).toList(), exam.getDraws(), exam.isShuffleQuestions(),
                    exam.isShuffleOptions(), exam.getOpensAt(), exam.getClosesAt(), exam.getStatus().toLowerCase(), exam.getVersion(), exam.getPublishedAt());
        }
    }
}
