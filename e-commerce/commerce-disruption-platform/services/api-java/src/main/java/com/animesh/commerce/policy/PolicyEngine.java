// Author: Animesh Kumar Dubey
package com.animesh.commerce.policy;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.stereotype.Component;

/** Deterministic checks that must pass before a recovery action can be approved. */
@Component
@EnableConfigurationProperties(PolicyProperties.class)
public class PolicyEngine {
    private final PolicyProperties properties;

    public PolicyEngine(PolicyProperties properties) {
        this.properties = properties;
    }

    public PolicyResult evaluate(String tenantId, String actionType, BigDecimal estimatedCost) {
        PolicyProperties.Rules rules = properties.rulesFor(tenantId);
        List<String> violations = new ArrayList<>();
        if (!rules.allowedActions().contains(actionType)) {
            violations.add("Action " + actionType + " is not allowed for this tenant.");
        }
        if (rules.maxCost() != null && estimatedCost.compareTo(rules.maxCost()) > 0) {
            violations.add("Estimated cost " + estimatedCost.toPlainString() + " is above the limit of "
                    + rules.maxCost().toPlainString() + ".");
        }
        if ("hold_for_review".equals(actionType) && estimatedCost.signum() != 0) {
            violations.add("Holding for review cannot carry a cost.");
        }
        return new PolicyResult(violations.isEmpty(), List.copyOf(violations), properties.version());
    }

    /** The outcome of one evaluation, with the policy version that produced it. */
    public record PolicyResult(boolean passed, List<String> violations, String version) { }
}
