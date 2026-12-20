// Author: Animesh Kumar Dubey
package com.animesh.commerce.events;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;

/** Case timeline queries, always scoped by tenant. */
public interface CaseEventRepository extends JpaRepository<CaseEvent, String> {
    boolean existsByTenantIdAndEventId(String tenantId, String eventId);

    List<CaseEvent> findAllByTenantIdAndCaseIdOrderByOccurredAtAsc(String tenantId, String caseId);
}
