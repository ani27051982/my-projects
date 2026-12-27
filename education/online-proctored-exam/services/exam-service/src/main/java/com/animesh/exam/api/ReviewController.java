// Author: Animesh Kumar Dubey
package com.animesh.exam.api;

import com.animesh.exam.policy.PolicySearchClient;
import com.animesh.exam.proctoring.ProctoringService;
import com.animesh.exam.review.ReviewCaseDocument;
import com.animesh.exam.review.ReviewService;
import com.animesh.exam.review.ReviewStatus;
import com.animesh.exam.review.RiskSignal;
import com.animesh.exam.support.Caller;
import com.animesh.exam.support.TransactionRetry;
import com.fasterxml.jackson.annotation.JsonUnwrapped;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/v1")
public class ReviewController {
    private final ReviewService reviews;
    private final ProctoringService proctoring;
    private final PolicySearchClient policies;
    private final TransactionRetry retry;

    public ReviewController(ReviewService reviews, ProctoringService proctoring, PolicySearchClient policies, TransactionRetry retry) {
        this.reviews = reviews;
        this.proctoring = proctoring;
        this.policies = policies;
        this.retry = retry;
    }

    @GetMapping("/reviews")
    public List<CaseResponse> list(Caller caller,
            @RequestParam(required = false) @Pattern(regexp = "open|decided|appealed|closed") String status) {
        caller.requireReviewer();
        return reviews.list(caller.tenantId(), status == null ? null : ReviewStatus.valueOf(status.toUpperCase()))
                .stream().map(CaseResponse::from).toList();
    }

    @PostMapping("/reviews")
    @ResponseStatus(HttpStatus.CREATED)
    public CaseResponse open(Caller caller, @Valid @RequestBody OpenReviewRequest request) {
        caller.requireReviewer();
        return CaseResponse.from(retry.execute(() -> reviews.open(caller.tenantId(), request.attemptId())));
    }

    @GetMapping("/reviews/{caseId}")
    public CaseDetailResponse get(Caller caller, @PathVariable String caseId) {
        caller.requireReviewer();
        ReviewCaseDocument review = reviews.get(caseId, caller.tenantId());
        String attemptId = review.getAttemptId();
        return new CaseDetailResponse(CaseResponse.from(review), reviews.attemptStatus(review).name().toLowerCase(),
                reviews.findRisk(attemptId, caller.tenantId()).orElse(null),
                proctoring.findSession(attemptId, caller.tenantId()).map(ProctoringController.SessionResponse::from).orElse(null),
                proctoring.timeline(attemptId, caller.tenantId()).stream().map(ProctoringController.WindowResponse::from).toList());
    }

    @PutMapping("/reviews/{caseId}/decision")
    public CaseResponse decide(Caller caller, @PathVariable String caseId, @Valid @RequestBody DecisionRequest request) {
        caller.requireReviewer();
        return CaseResponse.from(retry.execute(() ->
                reviews.decide(caseId, caller.tenantId(), caller.userId(), request.outcome(), request.reason())));
    }

    @PutMapping("/reviews/{caseId}/appeal-decision")
    public CaseResponse decideAppeal(Caller caller, @PathVariable String caseId, @Valid @RequestBody AppealDecisionRequest request) {
        caller.requireReviewer();
        return CaseResponse.from(retry.execute(() ->
                reviews.decideAppeal(caseId, caller.tenantId(), caller.userId(), request.outcome(), request.reason())));
    }

    @GetMapping("/attempts/{attemptId}/review")
    public StudentReviewResponse forStudent(Caller caller, @PathVariable String attemptId) {
        caller.requireStudent();
        return StudentReviewResponse.from(reviews.findForStudent(attemptId, caller));
    }

    @PostMapping("/attempts/{attemptId}/appeal")
    @ResponseStatus(HttpStatus.CREATED)
    public StudentReviewResponse appeal(Caller caller, @PathVariable String attemptId, @Valid @RequestBody AppealRequest request) {
        caller.requireStudent();
        return StudentReviewResponse.from(retry.execute(() -> reviews.appeal(attemptId, caller, request.statement())));
    }

    @GetMapping("/policies/search")
    public PolicySearchClient.Passages searchPolicies(Caller caller, @RequestParam("q") @NotBlank @Size(max = 500) String question) {
        caller.requireReviewer();
        return policies.search(caller.tenantId(), question);
    }

    public record OpenReviewRequest(@NotBlank String attemptId) { }

    public record DecisionRequest(@NotBlank @Pattern(regexp = "no_action|needs_follow_up|confirmed_violation") String outcome,
            @NotBlank @Size(max = 4000) String reason) { }

    public record AppealDecisionRequest(@NotBlank @Pattern(regexp = "upheld|overturned") String outcome,
            @NotBlank @Size(max = 4000) String reason) { }

    public record AppealRequest(@NotBlank @Size(min = 20, max = 4000) String statement) { }

    public record CaseResponse(String caseId, String attemptId, String source, String status, Double score,
            String reviewerId, String outcome, String reason, Instant createdAt, Instant decidedAt,
            ReviewCaseDocument.Appeal appeal) {
        static CaseResponse from(ReviewCaseDocument review) {
            return new CaseResponse(review.getId(), review.getAttemptId(), review.getSource(),
                    review.getStatus().name().toLowerCase(), review.getScore(), review.getReviewerId(), review.getOutcome(),
                    review.getReason(), review.getCreatedAt(), review.getDecidedAt(), review.getAppeal());
        }
    }

    /** attemptStatus: a decision is refused while the attempt is in progress. */
    public record CaseDetailResponse(@JsonUnwrapped CaseResponse review, String attemptStatus, RiskSignal risk,
            ProctoringController.SessionResponse session, List<ProctoringController.WindowResponse> timeline) { }

    /** The student sees the decision and its reason, not who made it. */
    public record StudentAppeal(String statement, Instant createdAt, String outcome, String reason, Instant decidedAt) { }

    public record StudentReviewResponse(String status, String outcome, String reason, Instant decidedAt, StudentAppeal appeal) {
        static StudentReviewResponse from(ReviewCaseDocument review) {
            ReviewCaseDocument.Appeal appeal = review.getAppeal();
            return new StudentReviewResponse(review.getStatus().name().toLowerCase(), review.getOutcome(), review.getReason(),
                    review.getDecidedAt(), appeal == null ? null : new StudentAppeal(appeal.statement(), appeal.createdAt(),
                            appeal.outcome(), appeal.reason(), appeal.decidedAt()));
        }
    }
}
