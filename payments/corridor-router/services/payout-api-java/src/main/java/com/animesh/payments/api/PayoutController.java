// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import com.animesh.payments.payout.AttemptRepository;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.PayoutService;
import com.animesh.payments.payout.PayoutService.Created;
import com.animesh.payments.payout.RouteDecisionRepository;
import com.animesh.payments.routing.RouteEntity;
import com.animesh.payments.routing.RouteRepository;
import com.animesh.payments.security.ApiKeyFilter;
import jakarta.validation.Valid;
import jakarta.validation.constraints.DecimalMin;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.math.BigDecimal;
import java.net.URI;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestAttribute;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
public class PayoutController {
    private final PayoutService service;
    private final AttemptRepository attempts;
    private final RouteDecisionRepository decisions;
    private final RouteRepository routes;

    public PayoutController(PayoutService service, AttemptRepository attempts, RouteDecisionRepository decisions,
            RouteRepository routes) {
        this.service = service;
        this.attempts = attempts;
        this.decisions = decisions;
        this.routes = routes;
    }

    @PostMapping("/payouts")
    public ResponseEntity<PayoutView> create(
            @RequestAttribute(ApiKeyFilter.MERCHANT_ATTRIBUTE) String merchantId,
            @RequestHeader("Idempotency-Key") @Size(min = 8, max = 64) String idempotencyKey,
            @Valid @RequestBody PayoutRequest request) {
        Created created = service.create(merchantId, idempotencyKey, request.toCommand());
        PayoutView view = view(created.payout());
        if (created.replayed()) {
            return ResponseEntity.ok().header("Idempotent-Replayed", "true").body(view);
        }
        // 202 means that no partner has given a final answer yet. The result follows by webhook.
        HttpStatus status = created.payout().getStatus().isFinal() ? HttpStatus.CREATED : HttpStatus.ACCEPTED;
        return ResponseEntity.status(status).location(URI.create("/api/v1/payouts/" + view.id())).body(view);
    }

    @GetMapping("/payouts/{id}")
    public PayoutView get(@RequestAttribute(ApiKeyFilter.MERCHANT_ATTRIBUTE) String merchantId,
            @PathVariable UUID id) {
        return view(service.get(merchantId, id));
    }

    @GetMapping("/routes")
    public List<RouteView> routes(@RequestParam @Pattern(regexp = "[A-Z]{3}-[A-Z]{3}") String corridor,
            @RequestParam(defaultValue = "1000") @DecimalMin("1") BigDecimal amount) {
        return routes.allowedRoutes(corridor, amount).stream().map(RouteView::of).toList();
    }

    private PayoutView view(Payout payout) {
        return PayoutView.of(payout, attempts.findByPayoutIdOrderByAttemptNo(payout.getId()),
                decisions.findByPayoutIdOrderByAttemptNo(payout.getId()));
    }

    public record RouteView(String routeId, String partner, String rail, BigDecimal feeBps, BigDecimal fixedFee,
            BigDecimal maxAmount) {
        static RouteView of(RouteEntity r) {
            return new RouteView(r.getRouteId(), r.getPartner(), r.getRail(), r.getFeeBps(), r.getFixedFee(),
                    r.getMaxAmount());
        }
    }
}
