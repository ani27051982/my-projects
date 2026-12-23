// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import java.time.Instant;
import java.util.List;
import java.util.Optional;
import org.springframework.data.domain.Limit;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

/** Queries cases only when the trusted tenant scope is supplied. */
public interface DisruptionCaseRepository extends JpaRepository<DisruptionCase, String> {
    List<DisruptionCase> findByTenantIdAndCreatedAtBeforeOrderByCreatedAtDesc(String tenantId, Instant before, Limit limit);

    Optional<DisruptionCase> findByTenantIdAndIdempotencyKey(String tenantId, String idempotencyKey);

    Optional<DisruptionCase> findFirstByTenantIdAndCorrelationKeyAndStatusOrderByCreatedAtDesc(
            String tenantId, String correlationKey, DisruptionCase.Status status);

    /**
     * Makes other transactions with the same tenant and correlation key wait until this one ends, so
     * that two related events arriving together open one case.
     */
    @Query(value = "SELECT count(*) FROM (SELECT pg_advisory_xact_lock(hashtextextended(:tenantId || ' ' || :key, 0))) AS held",
            nativeQuery = true)
    long lockCorrelation(@Param("tenantId") String tenantId, @Param("key") String key);
}
