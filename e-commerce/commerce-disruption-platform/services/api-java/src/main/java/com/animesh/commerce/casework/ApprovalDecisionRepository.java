// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import org.springframework.data.jpa.repository.JpaRepository;

/** Ensures one immutable decision per case in the starter approval flow. */
public interface ApprovalDecisionRepository extends JpaRepository<ApprovalDecision, String> {
    boolean existsByCaseIdAndTenantId(String caseId, String tenantId);
}
