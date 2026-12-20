// Author: Animesh Kumar Dubey
package com.animesh.commerce.policy;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import org.springframework.boot.context.properties.ConfigurationProperties;

/**
 * Recovery-approval policy from configuration (commerce.policy.*). A tenant entry replaces the default
 * rule set for that tenant; the version is stored with every approved decision.
 */
@ConfigurationProperties("commerce.policy")
public record PolicyProperties(String version, Rules defaults, Map<String, Rules> tenants) {
    public PolicyProperties {
        tenants = tenants == null ? Map.of() : Map.copyOf(tenants);
    }

    public Rules rulesFor(String tenantId) {
        return tenants.getOrDefault(tenantId, defaults);
    }

    /** Which recovery actions a tenant may approve, and the highest cost one approval may accept. */
    public record Rules(List<String> allowedActions, BigDecimal maxCost) {
        public Rules {
            allowedActions = allowedActions == null ? List.of() : List.copyOf(allowedActions);
        }
    }
}
