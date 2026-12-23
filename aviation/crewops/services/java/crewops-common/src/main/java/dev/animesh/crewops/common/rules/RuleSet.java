// Author: Animesh Kumar Dubey
package dev.animesh.crewops.common.rules;

import java.util.List;

/**
 * A versioned duty-rule set as stored in {@code rules/part117.json} and {@code roster.duty_rule_set}.
 */
public record RuleSet(String ruleSetId, int version, int reportBeforeDepartureMinutes,
                      int releaseAfterArrivalMinutes, List<Rule> rules) {

    public RuleSet {
        if (ruleSetId == null || ruleSetId.isBlank()) {
            throw new IllegalArgumentException("rule_set_id is required");
        }
        rules = List.copyOf(rules);
    }

    public String key() {
        return ruleSetId + ":" + version;
    }
}
