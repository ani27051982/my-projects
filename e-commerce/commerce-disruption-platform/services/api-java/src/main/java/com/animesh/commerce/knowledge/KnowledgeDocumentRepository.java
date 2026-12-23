// Author: Animesh Kumar Dubey
package com.animesh.commerce.knowledge;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

/** Uploaded knowledge documents, always listed per tenant. */
public interface KnowledgeDocumentRepository extends JpaRepository<KnowledgeDocument, String> {
    List<KnowledgeDocument> findAllByTenantIdOrderByUploadedAtDesc(String tenantId);

    @Query("SELECT COALESCE(MAX(d.version), 0) FROM KnowledgeDocument d WHERE d.tenantId = :tenant AND d.sourceId = :source")
    int newestVersion(@Param("tenant") String tenant, @Param("source") String source);

    /**
     * Unfinished versions that are due, locked so that two replicas never work on the same one. Versions
     * of one document wait for the version before them, so the newest text always ends up in use.
     */
    @Query(value = "SELECT d.id FROM commerce.knowledge_document d WHERE d.status IN ('PENDING', 'INDEXED') "
            + "AND d.next_attempt_at <= :now AND (d.claimed_until IS NULL OR d.claimed_until < :now) "
            + "AND NOT EXISTS (SELECT 1 FROM commerce.knowledge_document e WHERE e.tenant_id = d.tenant_id "
            + "AND e.source_id = d.source_id AND e.version < d.version AND e.status IN ('PENDING', 'INDEXED')) "
            + "ORDER BY d.next_attempt_at LIMIT :limit FOR UPDATE OF d SKIP LOCKED", nativeQuery = true)
    List<String> lockDue(@Param("now") Instant now, @Param("limit") int limit);

    @Modifying(clearAutomatically = true)
    @Query("UPDATE KnowledgeDocument d SET d.claimedUntil = :until WHERE d.id IN :ids")
    void claim(@Param("ids") List<String> ids, @Param("until") Instant until);

    @Modifying(clearAutomatically = true, flushAutomatically = true)
    @Query("UPDATE KnowledgeDocument d SET d.status = com.animesh.commerce.knowledge.KnowledgeDocument$Status.REPLACED "
            + "WHERE d.tenantId = :tenant AND d.sourceId = :source AND d.version < :version "
            + "AND d.status = com.animesh.commerce.knowledge.KnowledgeDocument$Status.ACTIVE")
    int replaceBefore(@Param("tenant") String tenant, @Param("source") String source, @Param("version") int version);

    @Query("SELECT MIN(d.uploadedAt) FROM KnowledgeDocument d WHERE d.status IN "
            + "(com.animesh.commerce.knowledge.KnowledgeDocument$Status.PENDING, "
            + "com.animesh.commerce.knowledge.KnowledgeDocument$Status.INDEXED)")
    Optional<Instant> oldestUnfinished();
}
