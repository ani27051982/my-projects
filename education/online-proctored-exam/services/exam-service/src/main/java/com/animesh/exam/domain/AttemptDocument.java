// Author: Animesh Kumar Dubey
package com.animesh.exam.domain;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.data.annotation.Id;
import org.springframework.data.mongodb.core.index.CompoundIndex;
import org.springframework.data.mongodb.core.mapping.Document;
import org.springframework.data.mongodb.core.mapping.Field;

@Document("attempts")
@CompoundIndex(name = "uniq_exam_student_idempotency",
        def = "{'tenant_id': 1, 'exam_id': 1, 'student_id': 1, 'idempotency_key': 1}", unique = true)
@CompoundIndex(name = "uniq_exam_student_attempt_number",
        def = "{'tenant_id': 1, 'exam_id': 1, 'student_id': 1, 'attempt_number': 1}", unique = true)
@CompoundIndex(name = "attempts_by_student", def = "{'tenant_id': 1, 'student_id': 1, 'created_at': -1}")
@CompoundIndex(name = "open_attempts_by_deadline", def = "{'status': 1, 'expires_at': 1}")
public class AttemptDocument {
    @Id private String id;
    @Field("exam_id") private String examId;
    @Field("exam_version") private int examVersion;
    @Field("tenant_id") private String tenantId;
    @Field("student_id") private String studentId;
    @Field("idempotency_key") private String idempotencyKey;
    @Field("attempt_number") private int attemptNumber;
    private List<PaperItem> paper;
    private AttemptStatus status;
    @Field("submit_reason") private SubmitReason submitReason;
    private Map<String, Object> answers = new LinkedHashMap<>();
    private Map<String, Mark> marks = new LinkedHashMap<>();
    private long sequence;
    @Field("created_at") private Instant createdAt;
    @Field("updated_at") private Instant updatedAt;
    @Field("expires_at") private Instant expiresAt;
    @Field("submitted_at") private Instant submittedAt;

    protected AttemptDocument() { }

    /** Starts an attempt. The deadline is set here, on the server. Only extra time given later can move it. */
    public AttemptDocument(String id, ExamDocument exam, String studentId, String idempotencyKey,
            int attemptNumber, int extraTimePercent, List<PaperItem> paper, Instant createdAt) {
        this.id = id;
        this.examId = exam.getId();
        this.examVersion = exam.getVersion();
        this.tenantId = exam.getTenantId();
        this.studentId = studentId;
        this.idempotencyKey = idempotencyKey;
        this.attemptNumber = attemptNumber;
        this.paper = List.copyOf(paper);
        this.status = AttemptStatus.IN_PROGRESS;
        this.createdAt = createdAt;
        this.updatedAt = createdAt;
        this.expiresAt = deadline(exam, createdAt, extraTimePercent);
    }

    static Instant deadline(ExamDocument exam, Instant startedAt, int extraTimePercent) {
        return startedAt.plus(Duration.ofSeconds(exam.getDurationMinutes() * 60L * (100 + extraTimePercent) / 100));
    }

    public boolean isOpenAt(Instant now) {
        return status == AttemptStatus.IN_PROGRESS && now.isBefore(expiresAt);
    }

    public String getId() { return id; }
    public String getExamId() { return examId; }
    public int getExamVersion() { return examVersion; }
    public String getTenantId() { return tenantId; }
    public String getStudentId() { return studentId; }
    public String getIdempotencyKey() { return idempotencyKey; }
    public int getAttemptNumber() { return attemptNumber; }
    public List<PaperItem> getPaper() { return paper == null ? List.of() : List.copyOf(paper); }
    public AttemptStatus getStatus() { return status; }
    public SubmitReason getSubmitReason() { return submitReason; }
    public Map<String, Object> getAnswers() { return Map.copyOf(answers); }
    public Map<String, Mark> getMarks() { return Map.copyOf(marks); }
    public long getSequence() { return sequence; }
    public Instant getCreatedAt() { return createdAt; }
    public Instant getExpiresAt() { return expiresAt; }
    public Instant getSubmittedAt() { return submittedAt; }

    /** One question of this student's paper, with the order of its options. */
    public record PaperItem(@Field("question_id") String questionId, List<String> options) { }
}
