// Author: Animesh Kumar Dubey
package com.animesh.payments.payout;

import com.animesh.payments.events.EventPublisher;
import com.animesh.payments.webhook.WebhookService;
import com.animesh.payments.compliance.ComplianceService;
import com.animesh.payments.compliance.ComplianceService.ComplianceResult;
import com.animesh.payments.orchestration.RouteOrchestrator;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.util.HexFormat;
import java.util.Optional;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

/** Creates payouts exactly once per idempotency key and runs them through compliance and routing. */
@Service
public class PayoutService {
    private final PayoutRepository payouts;
    private final ComplianceService compliance;
    private final RouteOrchestrator orchestrator;
    private final WebhookService webhooks;
    private final EventPublisher events;
    private final Clock clock;

    public PayoutService(PayoutRepository payouts, ComplianceService compliance,
            RouteOrchestrator orchestrator, WebhookService webhooks, EventPublisher events, Clock clock) {
        this.payouts = payouts;
        this.compliance = compliance;
        this.orchestrator = orchestrator;
        this.webhooks = webhooks;
        this.events = events;
        this.clock = clock;
    }

    public Created create(String merchantId, String idempotencyKey, NewPayout request) {
        webhooks.validate(request.callbackUrl());
        String hash = hash(request);
        Optional<Payout> existing = payouts.findByMerchantIdAndIdempotencyKey(merchantId, idempotencyKey);
        if (existing.isPresent()) {
            return replay(existing.get(), hash);
        }
        Payout payout = new Payout(merchantId, idempotencyKey, hash, request.amount(),
                request.sourceCurrency(), request.targetCurrency(), request.purpose(), request.merchantTier(),
                request.beneficiaryName(), request.beneficiaryAccount(), clock.instant());
        payout.setCallbackUrl(request.callbackUrl());
        try {
            payout = payouts.saveAndFlush(payout);
        } catch (DataIntegrityViolationException race) {
            // A concurrent request with the same key won; answer with its payout.
            return replay(payouts.findByMerchantIdAndIdempotencyKey(merchantId, idempotencyKey)
                    .orElseThrow(() -> race), hash);
        }
        ComplianceResult check = compliance.check(payout.getCorridor(), payout.getAmount(), payout.getPurpose(),
                payout.getBeneficiaryName());
        if (!check.allowed()) {
            payout.finish(PayoutStatus.REJECTED, String.join("; ", check.reasons()), clock.instant());
            return new Created(finished(payouts.save(payout)), false);
        }
        return new Created(finished(orchestrator.execute(payout)), false);
    }

    /** A final status goes to the merchant's webhook and to Kafka. */
    private Payout finished(Payout payout) {
        webhooks.enqueue(payout);
        events.payoutFinished(payout);
        return payout;
    }

    public Payout get(String merchantId, UUID id) {
        return payouts.findById(id).filter(p -> p.getMerchantId().equals(merchantId))
                .orElseThrow(() -> new PayoutNotFoundException(id));
    }

    private static Created replay(Payout payout, String hash) {
        if (!payout.getRequestHash().equals(hash)) {
            throw new IdempotencyConflictException();
        }
        return new Created(payout, true);
    }

    static String hash(NewPayout r) {
        String canonical = String.join("|", r.amount().stripTrailingZeros().toPlainString(),
                r.sourceCurrency(), r.targetCurrency(), String.valueOf(r.purpose()), r.merchantTier(),
                r.beneficiaryName(), r.beneficiaryAccount(), String.valueOf(r.callbackUrl()));
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(canonical.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(digest);
        } catch (NoSuchAlgorithmException impossible) {
            throw new IllegalStateException(impossible);
        }
    }

    public record NewPayout(BigDecimal amount, String sourceCurrency, String targetCurrency, String purpose,
            String merchantTier, String beneficiaryName, String beneficiaryAccount, String callbackUrl) {
    }

    public record Created(Payout payout, boolean replayed) {
    }

    public static class IdempotencyConflictException extends RuntimeException {
        public IdempotencyConflictException() {
            super("This Idempotency-Key was already used for a different payout request");
        }
    }

    public static class PayoutNotFoundException extends RuntimeException {
        public PayoutNotFoundException(UUID id) {
            super("Payout " + id + " was not found");
        }
    }
}
