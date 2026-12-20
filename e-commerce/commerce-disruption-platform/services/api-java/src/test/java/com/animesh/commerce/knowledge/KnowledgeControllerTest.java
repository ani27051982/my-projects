// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.animesh.commerce.agent.AgentAnalysisClient;
import com.animesh.commerce.agent.AgentUnavailableException;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jwt.Jwt;

class KnowledgeControllerTest {
    private AgentAnalysisClient agent;
    private KnowledgeDocumentRepository documents;
    private KnowledgeController controller;
    private final KnowledgeController.UploadRequest upload = new KnowledgeController.UploadRequest(
            "refund-policy-v2", "Refund policy", "refund_policy", "Refunds within 30 days.");

    @BeforeEach
    void setUp() {
        agent = mock(AgentAnalysisClient.class);
        documents = mock(KnowledgeDocumentRepository.class);
        controller = new KnowledgeController(agent, documents);
    }

    @Test
    void indexesForTheTokenTenantAndRecordsTheUpload() {
        when(agent.ingest(any())).thenReturn(Map.of("status", "indexed", "chunk_id", "abc123"));
        when(documents.save(any())).thenAnswer(call -> call.getArgument(0));
        var view = controller.upload(upload, jwt("tenant-a"));
        verify(agent).ingest(argThat(body -> "tenant-a".equals(body.get("tenant_id"))
                && "refund_policy".equals(body.get("category"))));
        assertEquals("abc123", view.chunkId());
        assertEquals("refund-policy-v2", view.sourceId());
        assertEquals("Refund policy", view.title());
        assertEquals("refund_policy", view.category());
        assertEquals("editor", view.uploadedBy());
    }

    @Test
    void missingChunkIdIsTreatedAsAnOutage() {
        when(agent.ingest(any())).thenReturn(Map.of("status", "indexed"), Map.of("chunk_id", " "));
        assertThrows(AgentUnavailableException.class, () -> controller.upload(upload, jwt("tenant-a")));
        assertThrows(AgentUnavailableException.class, () -> controller.upload(upload, jwt("tenant-a")));
        verify(documents, never()).save(any());
    }

    @Test
    void listsOnlyTheTenantsDocumentsAndNeedsATenant() {
        KnowledgeDocument doc = new KnowledgeDocument("doc-1", "tenant-a", "s", "t", "refund_policy", "c", "editor");
        when(documents.findAllByTenantIdOrderByUploadedAtDesc("tenant-a")).thenReturn(List.of(doc));
        var listed = controller.list(jwt("tenant-a"));
        assertEquals("doc-1", listed.get(0).id());
        assertEquals("tenant-a", doc.getTenantId());
        assertEquals("c", doc.getChunkId());
        Jwt noTenant = Jwt.withTokenValue("t").header("alg", "none").subject("editor").build();
        assertThrows(KnowledgeController.KnowledgeTenantMissingException.class, () -> controller.list(noTenant));
        Jwt blank = Jwt.withTokenValue("t").header("alg", "none").subject("editor").claim("tenant_id", " ").build();
        assertThrows(KnowledgeController.KnowledgeTenantMissingException.class, () -> controller.list(blank));
    }

    private static Jwt jwt(String tenant) {
        return Jwt.withTokenValue("t").header("alg", "none").subject("editor").claim("tenant_id", tenant).build();
    }
}
