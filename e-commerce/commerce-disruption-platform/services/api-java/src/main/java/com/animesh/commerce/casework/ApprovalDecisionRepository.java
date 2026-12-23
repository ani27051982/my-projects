// Author: Animesh Kumar Dubey
package com.animesh.commerce.casework;

import java.util.Optional;
import org.springframework.data.jpa.repository.JpaRepository;

/** One decision per case, which the database enforces. */
public interface ApprovalDecisionRepository extends JpaRepository<ApprovalDecision, String> {
    Optional<ApprovalDecision> findByCaseIdAndTenantId(String caseId, String tenantId);
}
