// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import com.animesh.commerce.security.Caller;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Clock;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.dao.DataIntegrityViolationException;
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
 * Lets knowledge editors add or replace policy and playbook text for their own tenant. The tenant
 * always comes from the signed token, so a document can never reach another tenant's evidence.
 * {@link KnowledgeSaga} brings an accepted document into use.
 */
@RestController
@RequestMapping("/api/v1/knowledge/documents")
public class KnowledgeController {
    private final KnowledgeDocumentRepository documents;
    private final Clock clock;

    public KnowledgeController(KnowledgeDocumentRepository documents, Clock clock) {
        this.documents = documents;
        this.clock = clock;
    }

    /** Saves a new version and answers at once. Its status shows when it is in use. */
    @PostMapping
    @ResponseStatus(HttpStatus.ACCEPTED)
    @PreAuthorize("hasAnyRole('KNOWLEDGE_EDITOR','INCIDENT_COMMANDER')")
    public DocumentView upload(@Valid @RequestBody UploadRequest request, @AuthenticationPrincipal Jwt jwt) {
        String tenant = Caller.tenant(jwt);
        int version = documents.newestVersion(tenant, request.sourceId()) + 1;
        try {
            return DocumentView.from(documents.saveAndFlush(new KnowledgeDocument("doc-" + UUID.randomUUID(), tenant,
                    request.sourceId(), version, request.title(), request.category(), request.text(),
                    jwt.getSubject(), clock.instant())));
        } catch (DataIntegrityViolationException race) {
            throw new VersionConflictException();
        }
    }

    @GetMapping
    @PreAuthorize("hasAnyRole('KNOWLEDGE_EDITOR','INCIDENT_COMMANDER','OPS_ANALYST')")
    public List<DocumentView> list(@AuthenticationPrincipal Jwt jwt) {
        return documents.findAllByTenantIdOrderByUploadedAtDesc(Caller.tenant(jwt)).stream()
                .map(DocumentView::from).toList();
    }

    public record UploadRequest(
            @NotBlank @Pattern(regexp = "[A-Za-z0-9._-]{1,200}") String sourceId,
            @NotBlank @Size(max = 200) String title,
            @NotBlank @Pattern(regexp = "inventory_policy|supplier_playbook|substitution_policy|fulfillment_playbook"
                    + "|carrier_policy|warehouse_playbook|customer_care_policy|refund_policy|service_playbook")
            String category,
            @NotBlank @Size(max = 12000) String text) { }

    /** {@code problem} says why a version is waiting for another try or has failed. */
    public record DocumentView(String id, String sourceId, int version, String title, String category, String status,
                               String chunkId, String problem, String uploadedBy, Instant uploadedAt) {
        static DocumentView from(KnowledgeDocument item) {
            return new DocumentView(item.getId(), item.getSourceId(), item.getVersion(), item.getTitle(),
                    item.getCategory(), item.getStatus().name(), item.getChunkId(), item.getLastError(),
                    item.getUploadedBy(), item.getUploadedAt());
        }
    }

    /** Two uploads of the same document arrived together; mapped to 409. */
    public static class VersionConflictException extends RuntimeException { }
}
