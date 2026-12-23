// Author: Animesh Kumar Dubey
package com.animesh.exam.repository;

import com.animesh.exam.domain.ExamDocument;
import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface ExamRepository {
    ExamDocument insert(ExamDocument exam);
    Optional<ExamDocument> findByIdAndTenant(String examId, String tenantId);
    Optional<ExamDocument> findPublishedByIdAndTenant(String examId, String tenantId);
    List<ExamDocument> findByTenant(String tenantId, boolean publishedOnly);
    Optional<ExamDocument> publish(String examId, String tenantId, List<ExamDocument.Question> questions, Instant now);
}
