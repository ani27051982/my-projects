// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

/** Uploaded knowledge documents, always listed per tenant. */
public interface KnowledgeDocumentRepository extends JpaRepository<KnowledgeDocument, String> {
    List<KnowledgeDocument> findAllByTenantIdOrderByUploadedAtDesc(String tenantId);
}
