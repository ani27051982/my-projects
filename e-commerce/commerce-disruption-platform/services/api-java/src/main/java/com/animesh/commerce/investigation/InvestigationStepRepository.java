// Author: Animesh Kumar Dubey
package com.animesh.commerce.investigation;

import java.util.List;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

public interface InvestigationStepRepository extends JpaRepository<InvestigationStep, InvestigationStep.Key> {
    @Query("SELECT s FROM InvestigationStep s WHERE s.key.investigationId = :id AND s.key.seq > :after ORDER BY s.key.seq")
    List<InvestigationStep> after(@Param("id") String id, @Param("after") int after);
}
