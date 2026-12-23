// Author: Animesh Kumar Dubey
package com.animesh.commerce.agent;

import java.util.Map;
import org.springframework.stereotype.Component;

/** The search index side of a knowledge document. Every call can be repeated without harm. */
@Component
public class KnowledgeClient {
    private final AgentCalls.Guarded agent;

    public KnowledgeClient(AgentCalls calls, AgentProperties settings) {
        this.agent = calls.guarded("knowledge", settings.knowledge());
    }

    /** Adds one version to the index without using it in searches yet, and returns its chunk id. */
    public String index(Map<String, ?> document) {
        if (agent.post("/internal/v1/knowledge/documents", document).get("chunk_id") instanceof String chunk
                && !chunk.isBlank()) {
            return chunk;
        }
        throw new AgentUnavailableException();
    }

    /** Uses this version in searches from now on, and only then removes the older ones. */
    public void activate(String tenant, String sourceId, int version) {
        agent.post("/internal/v1/knowledge/activate", version(tenant, sourceId, version));
    }

    /** Removes a version that could not be finished. */
    public void remove(String tenant, String sourceId, int version) {
        agent.post("/internal/v1/knowledge/remove", version(tenant, sourceId, version));
    }

    private static Map<String, ?> version(String tenant, String sourceId, int version) {
        return Map.of("tenant_id", tenant, "source_id", sourceId, "version", version);
    }
}
