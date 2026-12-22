// Author: Animesh Kumar Dubey
package com.animesh.exam.repository;

import com.animesh.exam.domain.AttemptDocument;
import com.animesh.exam.domain.Mark;
import com.animesh.exam.domain.SubmitReason;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;

public interface AttemptRepository {
    Optional<AttemptDocument> findById(String attemptId, String tenantId);
    List<AttemptDocument> findByExamAndStudent(String examId, String tenantId, String studentId);
    List<AttemptDocument> findByStudent(String tenantId, String studentId);
    List<AttemptDocument> findByExam(String examId, String tenantId);
    List<AttemptDocument> findOpenWithDeadlineBefore(Instant deadline, int limit);
    AttemptDocument insert(AttemptDocument attempt);
    Optional<AttemptDocument> saveAnswerIfSequenceAdvances(String attemptId, String tenantId, String studentId,
            String questionId, Object answer, long sequence, Instant now);
    Optional<AttemptDocument> submitIfInProgress(String attemptId, String tenantId, SubmitReason reason,
            Map<String, Mark> marks, Instant now);
    Optional<AttemptDocument> saveMark(String attemptId, String tenantId, String questionId, Mark mark);
}
