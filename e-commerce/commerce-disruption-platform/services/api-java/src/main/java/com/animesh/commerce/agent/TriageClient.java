// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import java.util.Map;
import org.springframework.stereotype.Component;

/** Triage and anomaly score for one operational event. Advisory, so it must never hold up the intake. */
@Component
public class TriageClient {
    private final AgentCalls.Guarded agent;

    public TriageClient(AgentCalls calls, AgentProperties settings) {
        this.agent = calls.guarded("triage", settings.triage());
    }

    public Map<String, Object> assessEvent(Map<String, ?> event) {
        return agent.post("/internal/v1/events/assess", event);
    }
}
