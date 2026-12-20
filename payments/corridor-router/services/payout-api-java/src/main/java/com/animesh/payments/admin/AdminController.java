// Author: Animesh Kumar Dubey
package com.animesh.payments.admin;

import com.animesh.payments.review.ReasonReview;
import com.animesh.payments.review.ReasonReviewService;
import com.animesh.payments.routing.PolicyClient;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import java.security.Principal;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

/** Operator endpoints, signed in through Keycloak with the "operator" realm role. */
@RestController
@RequestMapping("/api/v1/admin")
public class AdminController {
    private final ReasonReviewService reviews;
    private final PolicyClient policy;

    public AdminController(ReasonReviewService reviews, PolicyClient policy) {
        this.reviews = reviews;
        this.policy = policy;
    }

    @GetMapping("/reason-reviews")
    public List<ReviewView> openReviews() {
        return reviews.open().stream().map(ReviewView::of).toList();
    }

    @PostMapping("/reason-reviews/{id}/resolve")
    public ReviewView resolve(@PathVariable UUID id, @Valid @RequestBody Resolution body, Principal operator) {
        return ReviewView.of(reviews.resolve(id, body.isoCode(), operator.getName()));
    }

    @PostMapping("/routing/kill-switch")
    public Map<String, Object> killSwitch(@RequestParam boolean enabled) {
        return policy.setKillSwitch(enabled);
    }

    @GetMapping("/routing/rollout")
    public Map<String, Object> rollout() {
        return policy.rollout();
    }

    @PostMapping("/routing/rollout")
    public Map<String, Object> setRollout(@Valid @RequestBody RolloutChange body) {
        return policy.setRollout(body.mode(), body.canaryPercent());
    }

    public record Resolution(@NotBlank @Pattern(regexp = "[A-Z0-9]{4}") String isoCode) {
    }

    public record RolloutChange(@NotBlank @Pattern(regexp = "off|shadow|canary") String mode,
            @Min(0) @Max(100) int canaryPercent) {
    }

    public record ReviewView(UUID id, UUID payoutId, String routeId, String reasonText, String suggestedCode,
            double confidence, String source, String status, String resolvedCode, String resolvedBy) {
        static ReviewView of(ReasonReview r) {
            return new ReviewView(r.getId(), r.getPayoutId(), r.getRouteId(), r.getReasonText(),
                    r.getSuggestedCode(), r.getConfidence().doubleValue(), r.getSource(), r.getStatus(),
                    r.getResolvedCode(), r.getResolvedBy());
        }
    }
}
