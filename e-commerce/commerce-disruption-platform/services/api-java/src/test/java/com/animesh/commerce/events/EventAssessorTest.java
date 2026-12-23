// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.commerce.agent.TriageClient;
import com.animesh.commerce.agent.AgentUnavailableException;
import java.time.Instant;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class EventAssessorTest {
    private static final OperationalEvent EVENT = new OperationalEvent(1, "evt-1", "tenant-a", "carrier",
            "carrier_outage", "hub-7", "Hub 7 closed by flooding", Instant.parse("2026-12-20T05:00:00Z"), null);

    static Map<String, Object> response() {
        Map<String, Object> triage = new HashMap<>(Map.of("urgency", "urgent", "urgency_score", 0.9,
                "category", "carrier_outage", "category_score", 0.8, "category_matches_declared", true,
                "provider", "keyword", "model", "keyword-rules-v1"));
        Map<String, Object> anomaly = new HashMap<>(Map.of("score", 1.4, "is_anomaly", true,
                "model", "isolation-forest-v1"));
        return new HashMap<>(Map.of("triage", triage, "anomaly", anomaly));
    }

    @Test
    @SuppressWarnings("unchecked")
    void sendsTheEventAndReadsTheAssessment() {
        TriageClient agent = mock(TriageClient.class);
        when(agent.assessEvent(any())).thenReturn(response());
        EventAssessment result = new EventAssessor(agent, true).assess(EVENT).orElseThrow();
        assertEquals("urgent", result.urgency());
        assertEquals("carrier_outage", result.category());
        assertTrue(result.categoryMatchesDeclared());
        assertEquals(1.0, result.anomalyScore());
        assertTrue(result.anomalous());
        assertEquals("keyword-rules-v1 + isolation-forest-v1", result.assessedBy());
        ArgumentCaptor<Map<String, ?>> sent = ArgumentCaptor.forClass(Map.class);
        verify(agent).assessEvent(sent.capture());
        assertEquals("tenant-a", sent.getValue().get("tenant_id"));
        assertEquals("2026-12-20T05:00:00Z", sent.getValue().get("occurred_at"));
    }

    @Test
    void failuresAndDisabledAssessmentLeaveTheEventUnassessed() {
        TriageClient agent = mock(TriageClient.class);
        when(agent.assessEvent(any())).thenThrow(new AgentUnavailableException());
        assertTrue(new EventAssessor(agent, true).assess(EVENT).isEmpty());
        TriageClient unused = mock(TriageClient.class);
        assertTrue(new EventAssessor(unused, false).assess(EVENT).isEmpty());
        verify(unused, never()).assessEvent(any());
    }

    @Test
    @SuppressWarnings("unchecked")
    void rejectsResponsesWithTheWrongShape() {
        assertNull(EventAssessment.fromResponse(Map.of()));
        assertNull(EventAssessment.fromResponse(Map.of("triage", Map.of(), "anomaly", "x")));
        for (Object[] change : new Object[][] {
                {"triage", "urgency", 1}, {"triage", "category", 2},
                {"triage", "urgency", "panic"}, {"triage", "category", "meteor"},
                {"triage", "category_matches_declared", "yes"}, {"anomaly", "score", "high"},
                {"anomaly", "is_anomaly", "no"}}) {
            Map<String, Object> body = response();
            ((Map<String, Object>) body.get(change[0])).put((String) change[1], change[2]);
            assertNull(EventAssessment.fromResponse(body), java.util.Arrays.toString(change));
        }
        Map<String, Object> notFinite = response();
        ((Map<String, Object>) notFinite.get("anomaly")).put("score", Double.NaN);
        assertNull(EventAssessment.fromResponse(notFinite));
        Map<String, Object> low = response();
        ((Map<String, Object>) low.get("anomaly")).put("score", -2);
        ((Map<String, Object>) low.get("triage")).put("model", "m".repeat(300));
        ((Map<String, Object>) low.get("triage")).put("category_matches_declared", false);
        EventAssessment clipped = EventAssessment.fromResponse(low);
        assertEquals(0.0, clipped.anomalyScore());
        assertFalse(clipped.categoryMatchesDeclared());
        assertEquals(200, clipped.assessedBy().length());
    }
}
