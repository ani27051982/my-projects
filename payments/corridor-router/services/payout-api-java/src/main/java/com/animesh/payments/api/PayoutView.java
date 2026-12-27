// Author: Animesh Kumar Dubey
package com.animesh.payments.api;

import com.animesh.payments.payout.Attempt;
import com.animesh.payments.payout.Payout;
import com.animesh.payments.payout.RouteDecision;
import java.math.BigDecimal;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

/**
 * What a merchant sees about a payout. The beneficiary account is masked. The amount and the fees are
 * in {@code amountCurrency}, the currency the beneficiary receives.
 */
public record PayoutView(UUID id, String status, String corridor, BigDecimal amount, String amountCurrency,
        String sourceCurrency, String targetCurrency, String purpose, String beneficiaryName,
        String beneficiaryAccount, String failureReason, Instant createdAt, Instant updatedAt,
        List<AttemptView> attempts, List<DecisionView> decisions) {

    public record AttemptView(int attemptNo, String routeId, String status, String partnerReference,
            int statusChecks, String reasonText, String isoReason, long latencyMs, BigDecimal fee) {
    }

    public record DecisionView(int attemptNo, String chosenRoute, String policyVersion, String mode,
            String propensities, boolean explored) {
    }

    public static PayoutView of(Payout p, List<Attempt> attempts, List<RouteDecision> decisions) {
        return new PayoutView(p.getId(), p.getStatus().name(), p.getCorridor(), p.getAmount(),
                p.getAmountCurrency(), p.getSourceCurrency(), p.getTargetCurrency(), p.getPurpose(),
                p.getBeneficiaryName(),
                mask(p.getBeneficiaryAccount()), p.getFailureReason(), p.getCreatedAt(), p.getUpdatedAt(),
                attempts.stream().map(a -> new AttemptView(a.getAttemptNo(), a.getRouteId(), a.getStatus().name(),
                        a.getPartnerReference(), a.getStatusChecks(), a.getReasonText(), a.getIsoReason(), a.getLatencyMs(),
                        a.getFeeAmount())).toList(),
                decisions.stream().map(d -> new DecisionView(d.getAttemptNo(), d.getChosenRoute(),
                        d.getPolicyVersion(), d.getMode(), d.getPropensities(), d.isExplored())).toList());
    }

    static String mask(String account) {
        return account.length() <= 4 ? "****" : "****" + account.substring(account.length() - 4);
    }
}
