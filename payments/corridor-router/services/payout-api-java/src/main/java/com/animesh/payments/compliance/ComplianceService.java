// Author: Animesh Kumar Dubey
package com.animesh.payments.compliance;

import com.animesh.payments.config.CorridorProperties;
import java.math.BigDecimal;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.stereotype.Service;

/**
 * Deterministic checks that run before any model sees a payout: sanctions screening, corridor
 * limits and purpose codes. The model can never route a payout that fails these checks.
 */
@Service
public class ComplianceService {
    private final CorridorProperties.Compliance rules;
    private final List<Set<String>> sanctioned;

    public ComplianceService(CorridorProperties properties) {
        this.rules = properties.compliance();
        this.sanctioned = rules.sanctionedNames().stream().map(ComplianceService::tokens).toList();
    }

    public ComplianceResult check(String corridor, BigDecimal amount, String purpose,
            String beneficiaryName) {
        List<String> reasons = new ArrayList<>();
        BigDecimal limit = rules.corridorLimits().get(corridor);
        if (limit == null) {
            reasons.add("Corridor " + corridor + " is not supported");
        } else if (amount.compareTo(limit) > 0) {
            reasons.add("Amount is above the " + corridor + " limit of " + limit.toPlainString());
        }
        if (purpose != null && !rules.purposes().contains(purpose)) {
            reasons.add("Unknown purpose code " + purpose);
        }
        if (purpose == null && rules.purposeRequiredAbove() != null
                && amount.compareTo(rules.purposeRequiredAbove()) > 0) {
            reasons.add("A purpose code is required above " + rules.purposeRequiredAbove().toPlainString());
        }
        if (isSanctioned(beneficiaryName)) {
            reasons.add("Beneficiary matches a sanctions list entry");
        }
        return new ComplianceResult(reasons.isEmpty(), List.copyOf(reasons));
    }

    boolean isSanctioned(String name) {
        Set<String> candidate = tokens(name);
        return !candidate.isEmpty() && sanctioned.stream().anyMatch(candidate::containsAll);
    }

    /** Lower-case, accent-free word set, so word order and punctuation do not matter. */
    static Set<String> tokens(String name) {
        String plain = Normalizer.normalize(name == null ? "" : name, Normalizer.Form.NFD)
                .replaceAll("\\p{M}", "")
                .toLowerCase(Locale.ROOT)
                .replaceAll("[^a-z0-9 ]", " ");
        return java.util.Arrays.stream(plain.split("\\s+"))
                .filter(token -> !token.isBlank())
                .collect(Collectors.toUnmodifiableSet());
    }

    public record ComplianceResult(boolean allowed, List<String> reasons) {
    }
}
