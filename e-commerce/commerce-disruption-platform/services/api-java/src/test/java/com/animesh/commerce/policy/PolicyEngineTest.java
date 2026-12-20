// Author: Animesh Kumar Dubey
package com.animesh.commerce.policy;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class PolicyEngineTest {
    private final PolicyEngine engine = new PolicyEngine(new PolicyProperties("2026-12-20",
            new PolicyProperties.Rules(List.of("reroute_inventory", "split_shipment", "hold_for_review"),
                    new BigDecimal("5000")),
            Map.of("strict", new PolicyProperties.Rules(List.of("hold_for_review"), new BigDecimal("0")),
                    "unlimited", new PolicyProperties.Rules(null, null))));

    @Test
    void allowedActionWithinLimitPasses() {
        var result = engine.evaluate("tenant-a", "reroute_inventory", new BigDecimal("4999.99"));
        assertTrue(result.passed());
        assertEquals(List.of(), result.violations());
        assertEquals("2026-12-20", result.version());
    }

    @Test
    void tenantRulesReplaceTheDefaults() {
        var result = engine.evaluate("strict", "reroute_inventory", new BigDecimal("10"));
        assertFalse(result.passed());
        assertEquals(List.of("Action reroute_inventory is not allowed for this tenant.",
                "Estimated cost 10 is above the limit of 0."), result.violations());
    }

    @Test
    void holdForReviewCannotCarryACost() {
        assertEquals(List.of("Holding for review cannot carry a cost."),
                engine.evaluate("tenant-a", "hold_for_review", new BigDecimal("1")).violations());
        assertTrue(engine.evaluate("tenant-a", "hold_for_review", BigDecimal.ZERO).passed());
    }

    @Test
    void missingLimitMeansNoCostCheckAndNoActionsAllowed() {
        var result = engine.evaluate("unlimited", "split_shipment", new BigDecimal("1000000"));
        assertEquals(List.of("Action split_shipment is not allowed for this tenant."), result.violations());
    }

    @Test
    void missingTenantMapIsEmpty() {
        assertEquals(Map.of(), new PolicyProperties("v", null, null).tenants());
    }
}
