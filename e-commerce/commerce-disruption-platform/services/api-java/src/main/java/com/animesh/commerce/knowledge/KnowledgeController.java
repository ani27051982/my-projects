// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import com.animesh.commerce.agent.AgentAnalysisClient;
import com.animesh.commerce.agent.AgentUnavailableException;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/**
 * Lets knowledge editors add policy and playbook text for their own tenant. The tenant always comes
 * from the signed token, so a document can never be indexed into another tenant's evidence.
 */
@RestController
@RequestMapping("/api/v1/knowledge/documents")
public class KnowledgeController {
    private final AgentAnalysisClient agent;
    private final KnowledgeDocumentRepository documents;

    public KnowledgeController(AgentAnalysisClient agent, KnowledgeDocumentRepository documents) {
        this.agent = agent;
        this.documents = documents;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.CREATED)
    @PreAuthorize("hasAnyRole('KNOWLEDGE_EDITOR','INCIDENT_COMMANDER')")
    public DocumentView upload(@Valid @RequestBody UploadRequest request, @AuthenticationPrincipal Jwt jwt) {
        String tenant = tenant(jwt);
        Map<String, Object> indexed = agent.ingest(Map.of(
                "tenant_id", tenant,
                "source_id", request.sourceId(),
                "title", request.title(),
                "category", request.category(),
                "text", request.text()));
        if (!(indexed.get("chunk_id") instanceof String chunkId) || chunkId.isBlank()) {
            throw new AgentUnavailableException();
        }
        return DocumentView.from(documents.save(new KnowledgeDocument("doc-" + UUID.randomUUID(), tenant,
                request.sourceId(), request.title(), request.category(), chunkId, jwt.getSubject())));
    }

    @GetMapping
    @PreAuthorize("hasAnyRole('KNOWLEDGE_EDITOR','INCIDENT_COMMANDER','OPS_ANALYST')")
    public List<DocumentView> list(@AuthenticationPrincipal Jwt jwt) {
        return documents.findAllByTenantIdOrderByUploadedAtDesc(tenant(jwt)).stream().map(DocumentView::from).toList();
    }

    private static String tenant(Jwt jwt) {
        String value = jwt.getClaimAsString("tenant_id");
        if (value == null || value.isBlank()) throw new KnowledgeTenantMissingException();
        return value;
    }

    public record UploadRequest(
            @NotBlank @Pattern(regexp = "[A-Za-z0-9._-]{1,200}") String sourceId,
            @NotBlank @Size(max = 200) String title,
            @NotBlank @Pattern(regexp = "inventory_policy|supplier_playbook|substitution_policy|fulfillment_playbook"
                    + "|carrier_policy|warehouse_playbook|customer_care_policy|refund_policy|service_playbook")
            String category,
            @NotBlank @Size(max = 12000) String text) { }

    public record DocumentView(String id, String sourceId, String title, String category, String chunkId,
                               String uploadedBy, Instant uploadedAt) {
        static DocumentView from(KnowledgeDocument item) {
            return new DocumentView(item.getId(), item.getSourceId(), item.getTitle(), item.getCategory(),
                    item.getChunkId(), item.getUploadedBy(), item.getUploadedAt());
        }
    }

    /** Thrown when the token carries no tenant; mapped to 403 TENANT_SCOPE_REQUIRED. */
    public static class KnowledgeTenantMissingException extends RuntimeException { }
}
