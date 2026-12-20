// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import java.util.List;
import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

/** Queries cases only when the trusted tenant scope is supplied. */
public interface DisruptionCaseRepository extends JpaRepository<DisruptionCase, String> {
    List<DisruptionCase> findAllByTenantIdOrderByCreatedAtDesc(String tenantId);

    Optional<DisruptionCase> findByTenantIdAndIdempotencyKey(String tenantId, String idempotencyKey);

    Optional<DisruptionCase> findFirstByTenantIdAndCorrelationKeyAndStatusOrderByCreatedAtDesc(
            String tenantId, String correlationKey, String status);
}
