// Author: Animesh Kumar Dubey
package com.animesh.payments.admin;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.HeldPayoutService;
import com.animesh.payments.payout.HeldResolution;
import com.animesh.payments.payout.Payout;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.security.Principal;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/** Operator endpoints for payouts whose partner never answered. */
@RestController
@RequestMapping("/api/v1/admin/payouts")
public class HeldPayoutController {
    private final HeldPayoutService held;
    private final AttemptRepository attempts;

    public HeldPayoutController(HeldPayoutService held, AttemptRepository attempts) {
        this.held = held;
        this.attempts = attempts;
    }

    @GetMapping("/held")
    public List<HeldView> heldPayouts() {
        return held.held().stream().map(this::view).toList();
    }

    @PostMapping("/{id}/resolve")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public ResolutionView resolve(@PathVariable UUID id, @Valid @RequestBody Finding body, Principal operator) {
        HeldResolution saved = held.resolve(id, body.outcome(), body.reason(), body.partnerReference(),
                operator.getName());
        return new ResolutionView(saved.getId(), saved.getOutcome(), saved.getReason(), saved.getPartnerReference(),
                saved.getResolvedBy(), saved.getResolvedAt());
    }

    /** Carries what an operator needs to ask the partner: the route and the message id it knows. */
    private HeldView view(Payout payout) {
        Attempt last = attempts.findByPayoutIdOrderByAttemptNo(payout.getId()).getLast();
        return new HeldView(payout.getId(), payout.getMerchantId(), payout.getCorridor(), payout.getAmount(),
                payout.getAmountCurrency(), last.getRouteId(), last.getMessageId(), last.getStatusChecks(),
                payout.getCreatedAt(), payout.getUpdatedAt());
    }

    public record Finding(@NotNull @Pattern(regexp = "SETTLED|NOT_SENT") String outcome,
            @NotBlank @Size(max = 500) String reason, @Size(max = 64) String partnerReference) {
    }

    public record HeldView(UUID payoutId, String merchantId, String corridor, BigDecimal amount,
            String amountCurrency, String routeId, String messageId, int statusChecks, Instant createdAt,
            Instant heldSince) {
    }

    public record ResolutionView(UUID payoutId, String outcome, String reason, String partnerReference,
            String resolvedBy, Instant resolvedAt) {
    }
}
