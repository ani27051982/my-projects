// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

/** Investigations; reads for a caller are always scoped by tenant. */
public interface InvestigationRepository extends JpaRepository<Investigation, String> {
    Optional<Investigation> findByIdAndCaseIdAndTenantId(String id, String caseId, String tenantId);

    List<Investigation> findByTenantIdAndCaseIdOrderByCreatedAtDesc(String tenantId, String caseId);

    boolean existsByTenantIdAndCaseIdAndCreatedAtAfter(String tenantId, String caseId, Instant createdAt);

    @Query("SELECT i.id FROM Investigation i WHERE i.expiresAt < :now AND i.status IN "
            + "(com.animesh.commerce.investigation.Investigation$Status.QUEUED, "
            + "com.animesh.commerce.investigation.Investigation$Status.RUNNING)")
    List<String> expired(@Param("now") Instant now);

    long countByStatusIn(List<Investigation.Status> statuses);
}
